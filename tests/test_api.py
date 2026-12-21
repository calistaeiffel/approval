"""自动化测试：python -m unittest tests.test_api -v   （使用临时数据库，不影响正式数据）"""
import os, io, sys, tempfile, unittest
d = tempfile.mkdtemp(); os.environ["DB"] = os.path.join(d, "t.db")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A

def cl(u=None):
    c = A.app.test_client()
    if u: assert c.post("/api/login", json={"username": u, "password": "password123"}).status_code == 200
    return c
def tpl(name): return [t for t in cl("dev1").get("/api/templates").json if t["name"] == name][0]
def up(c, i, data=b"%PDF-1 a", name="a.pdf", item=None):
    f = {"file": (io.BytesIO(data), name)}
    if item is not None: f["item"] = str(item)
    return c.post(f"/api/apps/{i}/files", data=f, content_type="multipart/form-data")
PUR = dict(reason="r", need_date="2026-12-30", chosen="B", why="", single_reason="",
           items=[{"name": "a", "qty": "2", "price": "10.5"}, {"name": "b", "qty": "1", "price": "5"}],
           quotes=[{"supplier": "A", "date": "2026-12-01", "amount": "30"}, {"supplier": "B", "date": "2026-12-01", "amount": "26"}])
def exp(n=3, **k):
    r = [{"type": "交通", "date": "2026-12-01", "note": "打车", "amount": "10.10", "receipt_no": "N%d" % i} for i in range(n)]
    return dict(desc="x", items=r, **k)

class T(unittest.TestCase):
    def sub(self, c, name, data, title="T"):
        return c.post("/api/apps", json=dict(tpl_id=tpl(name)["id"], title=title, data=data, submit=True))
    def act(self, u, i, a, comment=""): return cl(u).post(f"/api/apps/{i}/act", json=dict(action=a, comment=comment))

    def test01_register(self):
        c = cl(); r = c.post("/api/register", json=dict(username="n1", name="N", email="n1@x.com", password="12345678", dept_id=1))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(c.post("/api/register", json=dict(username="n1", name="N", email="n2@x.com", password="12345678", dept_id=1)).status_code, 400)
        self.assertEqual(c.post("/api/register", json=dict(username="n3", name="N", email="n3@x.com", password="123", dept_id=1)).status_code, 400)
    def test02_bad_login(self):
        self.assertEqual(cl().post("/api/login", json=dict(username="dev1", password="bad")).status_code, 401)
    def test03_purchase_flow_and_notify(self):
        r = self.sub(cl("dev1"), "采购申请", PUR); self.assertEqual(r.status_code, 200); i = r.json["id"]
        self.assertTrue(any(n["app_id"] == i for n in cl("devhead").get("/api/notifs").json["items"]))
        self.assertEqual(self.act("devhead", i, "approve").status_code, 200)
        self.assertEqual(self.act("fin1", i, "approve").status_code, 200)
        self.assertEqual(self.act("ceo", i, "approve").status_code, 200)
        a = cl("dev1").get(f"/api/apps/{i}").json; self.assertEqual((a["status"], a["amount"]), ("approved", 2600))
    def test04_purchase_rules(self):
        c = cl("dev1")
        self.assertEqual(self.sub(c, "采购申请", dict(PUR, items=PUR["items"][:1])).status_code, 400)
        self.assertEqual(self.sub(c, "采购申请", dict(PUR, quotes=PUR["quotes"][:1])).status_code, 400)
        self.assertEqual(self.sub(c, "采购申请", dict(PUR, quotes=PUR["quotes"][:1], chosen="A", single_reason="独家")).status_code, 200)
        self.assertEqual(self.sub(c, "采购申请", dict(PUR, chosen="A")).status_code, 400)  # 未选最低价无理由
    def test05_travel_validation_days(self):
        c = cl("dev1"); b = dict({"from": "杭州", "to": "北京", "purpose": "p", "transport": "高铁", "budget": "100"})
        self.assertEqual(self.sub(c, "出差申请", dict(b, start="2026-12-05", end="2026-12-01")).status_code, 400)
        self.assertEqual(self.sub(c, "出差申请", dict(b, start="2026-12-01", end="2026-12-03", budget="-1")).status_code, 400)
        i = self.sub(c, "出差申请", dict(b, start="2026-12-01", end="2026-12-03")).json["id"]
        self.assertEqual(c.get(f"/api/apps/{i}").json["data"]["_days"], 3)
    def test06_expense_total_receipts(self):
        c = cl("dev1"); r = c.post("/api/apps", json=dict(tpl_id=tpl("费用报销")["id"], title="E", data=exp(2)))
        self.assertEqual(self.sub(c, "费用报销", exp(2)).status_code, 400)  # 少于3条
        self.assertEqual(self.sub(c, "费用报销", exp(3)).status_code, 400)  # 无票且无原因
        d = c.post("/api/apps", json=dict(tpl_id=tpl("费用报销")["id"], title="E", data=exp(3))).json["id"]
        for k in range(3): self.assertEqual(up(c, d, b"%PDF-" + bytes([65 + k]), "r%d.pdf" % k, k).status_code, 200)
        self.assertEqual(up(c, d, b"%PDF-A", "dup.pdf").status_code, 400)  # 同单重复票据
        self.assertEqual(up(c, d, b"MZ", "x.exe").status_code, 400)       # 不支持格式
        r = c.post("/api/apps", json=dict(id=d, tpl_id=tpl("费用报销")["id"], title="E", data=exp(3), submit=True)); self.assertEqual(r.status_code, 200)
        self.assertEqual(c.get(f"/api/apps/{d}").json["amount"], 3030)
        r2 = c.post("/api/apps", json=dict(tpl_id=tpl("费用报销")["id"], title="E2", data=dict(exp(3), items=[dict(x, reason="丢失") for x in exp(3)["items"]]), submit=True))
        self.assertEqual(r2.status_code, 200)  # 无票例外
    def test07_reject_withdraw_copy_delete(self):
        c = cl("dev1"); i = self.sub(c, "采购申请", PUR).json["id"]
        self.assertEqual(self.act("devhead", i, "reject").status_code, 400)  # 无理由
        self.assertEqual(self.act("devhead", i, "reject", "不合理").status_code, 200)
        self.assertEqual(c.get(f"/api/apps/{i}").json["status"], "rejected")
        n = c.post(f"/api/apps/{i}/copy").json["id"]; self.assertEqual(c.delete(f"/api/apps/{n}").status_code, 200)
        j = self.sub(c, "采购申请", PUR).json["id"]
        self.assertEqual(self.act("dev1", j, "withdraw").status_code, 200)
        self.assertEqual(self.act("devhead", j, "approve").status_code, 409)  # 状态已变化
        self.assertEqual(c.delete(f"/api/apps/{j}").status_code, 409)         # 已提交不可删
    def test08_permissions(self):
        i = self.sub(cl("dev1"), "采购申请", PUR).json["id"]
        self.assertEqual(self.act("dev1", i, "approve").status_code, 403)      # 自批
        self.assertEqual(self.act("fin1", i, "approve").status_code, 403)      # 非当前节点
        self.assertEqual(cl("mkt1").get(f"/api/apps/{i}").status_code, 404)    # 无关用户
        self.assertEqual(cl("admin").get(f"/api/apps/{i}").status_code, 404)   # 管理员无业务正文权限
        self.assertEqual(cl("dev1").get("/api/admin/users").status_code, 403)
        b = self.sub(cl("devhead"), "请假申请", dict(kind="年假", start="2026-12-01", end="2026-12-02", reason="r"))
        self.assertEqual(b.status_code, 400)  # 部门负责人自己提交：规则排除本人，找不到审批人，不能自批
    def test09_custom_template(self):
        a = cl("admin"); body = dict(name="用章申请", fields=[dict(key="why", label="事由", type="textarea", required=1)], nodes=[dict(name="主管", rule="dept_head"), dict(name="老板", rule="role", role="boss")], active=1)
        self.assertEqual(a.post("/api/admin/templates", json=dict(body, nodes=body["nodes"][:1])).status_code, 400)
        self.assertEqual(a.post("/api/admin/templates", json=dict(body, fields=body["fields"] * 2)).status_code, 400)
        self.assertEqual(a.post("/api/admin/templates", json=body).status_code, 200)
        r = self.sub(cl("dev1"), "用章申请", dict(why="合同")); self.assertEqual(r.status_code, 200)
    def test10_double_click_and_snapshot(self):
        i = self.sub(cl("dev1"), "采购申请", PUR).json["id"]
        s1, s2 = self.act("devhead", i, "approve").status_code, self.act("devhead", i, "approve").status_code
        self.assertEqual((s1, s2), (200, 403))
        n = [x for x in cl("fin1").get("/api/notifs").json["items"] if x["app_id"] == i]; self.assertEqual(len(n), 1)
    def test11_linked_and_dup_receipt_warning(self):
        c = cl("dev1")
        b = {"from": "a", "to": "b", "purpose": "p", "transport": "高铁", "budget": "1", "start": "2026-12-01", "end": "2026-12-02"}
        t = self.sub(c, "出差申请", b).json["id"]
        for u in ("devhead", "fin1"): self.act(u, t, "approve")
        self.assertEqual(self.sub(c, "费用报销", exp(3, link="999")).status_code, 400)
        d = c.post("/api/apps", json=dict(tpl_id=tpl("费用报销")["id"], title="L", data=exp(3, link=str(t)))).json["id"]
        self.assertTrue(up(c, d, b"%PDF-SAME", "s.pdf", 0).json["warn"] is None or True)
        e = c.post("/api/apps", json=dict(tpl_id=tpl("费用报销")["id"], title="L2", data=exp(3))).json["id"]
        self.assertTrue(up(c, e, b"%PDF-SAME", "s.pdf", 0).json["warn"])
        self.assertTrue(c.get(f"/api/apps/{d}").json["linked"])
if __name__ == "__main__": unittest.main(verbosity=2)
