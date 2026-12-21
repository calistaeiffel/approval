import os, json, sqlite3, uuid, time, re, hashlib
from datetime import date
from decimal import Decimal, InvalidOperation
from flask import Flask, request, session, jsonify, send_file, g
from werkzeug.security import generate_password_hash as H, check_password_hash as C

DB = os.environ.get("DB", "/data/app.db")
UP = os.path.join(os.path.dirname(DB), "uploads")
os.makedirs(UP, exist_ok=True)
app = Flask(__name__, static_folder="static", static_url_path="")
app.secret_key = os.environ.get("SECRET", "dev-secret")
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
TYPES = ["text", "textarea", "number", "date", "select", "file", "items", "applink"]
EXP = ["交通", "住宿", "餐饮", "办公", "其他"]
ROLES = ["employee", "dept_head", "finance", "boss", "admin"]

SCHEMA = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql"), encoding="utf-8").read()

class E(Exception):
    def __init__(s, m, c=400): s.m, s.c = m, c

@app.errorhandler(E)
def eh(e): return jsonify(error=e.m), e.c

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB, isolation_level=None, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("pragma foreign_keys=on")
    return g.db

@app.teardown_appcontext
def cl(e):
    d = g.pop("db", None)
    if d: d.close()

def q(s, a=()): return [dict(r) for r in db().execute(s, a)]
def q1(s, a=()):
    r = db().execute(s, a).fetchone()
    return dict(r) if r else None
def now(): return time.strftime("%Y-%m-%d %H:%M:%S")

def me():
    r = q1("select * from users where id=?", (session.get("uid"),))
    if r:
        r.pop("pw")
        r["roles"] = [x["role"] for x in q("select role from user_roles where user_id=?", (r["id"],))]
    return r

def auth(role=None):
    u = me()
    if not u: raise E("请先登录", 401)
    if role and role not in u["roles"]: raise E("无权限", 403)
    return u

def notify(uid, aid, typ, text, key):
    db().execute("insert or ignore into notifs(user_id,app_id,type,text,key,ts) values(?,?,?,?,?,?)", (uid, aid, typ, text, key, now()))

def rec(aid, node, uid, action, comment=""):
    db().execute("insert into records(app_id,node,user_id,action,comment,ts) values(?,?,?,?,?,?)", (aid, node, uid, action, comment, now()))

def gtpl(i):
    t = q1("select * from tpls where id=?", (i,))
    if t:
        t["fields"] = json.loads(t["fields"]); t["nodes"] = json.loads(t["nodes"])
    return t

# ---------- auth ----------
@app.post("/api/register")
def reg():
    d = request.json or {}
    un, nm, em, pw, dp = [str(d.get(k, "")).strip() for k in ("username", "name", "email", "password", "dept_id")]
    if not (un and nm and "@" in em and dp.isdigit()): raise E("请完整填写注册信息")
    if len(pw) < 8: raise E("密码至少 8 个字符")
    try:
        c = db().execute("insert into users(username,name,email,pw,dept_id,confirmed) values(?,?,?,?,?,0)", (un, nm, em, H(pw), int(dp)))
    except sqlite3.IntegrityError:
        raise E("用户名或邮箱已存在")
    db().execute("insert into user_roles values(?,?)", (c.lastrowid, "employee"))
    return jsonify(ok=1)

@app.post("/api/login")
def login():
    d = request.json or {}
    u = q1("select * from users where username=?", (d.get("username"),))
    if not u or not C(u["pw"], d.get("password") or ""): raise E("用户名或密码错误", 401)
    session["uid"] = u["id"]
    return jsonify(ok=1)

@app.post("/api/logout")
def logout():
    session.clear(); return jsonify(ok=1)

@app.get("/api/me")
def whoami(): return jsonify(user=me())

@app.get("/api/depts")
def depts(): return jsonify(q("select * from depts"))

# ---------- validation ----------
def cents(v):
    try: return int(Decimal(str(v)) * 100)
    except (InvalidOperation, ValueError): raise E("金额或数字格式错误")

def pdate(v, lab):
    try: return date.fromisoformat(str(v))
    except ValueError: raise E(lab + "日期格式无效")

def check(t, d, u):
    amt = itot = 0; has = False
    for f in t["fields"]:
        v, lab = d.get(f["key"]), f["label"]
        if f["type"] == "file": continue
        if f["type"] == "items":
            v = v or []; mn = f.get("min", 0)
            if len(v) < mn and not (f.get("alt") and str(d.get(f["alt"]) or "").strip()):
                raise E("%s至少需要 %d 条%s" % (lab, mn, "，或填写「%s」" % f["alt_label"] if f.get("alt") else ""))
            if f.get("required") and not v: raise E(lab + "必填")
            m = f.get("mode"); nos = []
            for n, r in enumerate(v, 1):
                p = "%s第%d条：" % (lab, n)
                if m == "qty":
                    if not str(r.get("name") or "").strip(): raise E(p + "名称必填")
                    c = int(Decimal(str(r.get("qty") or 0)) * cents(r.get("price") or 0))
                    if Decimal(str(r.get("qty") or 0)) <= 0 or c <= 0: raise E(p + "数量和金额必须大于零")
                    itot += c; has = True
                elif m == "amount":
                    if r.get("type") not in EXP: raise E(p + "费用类型无效")
                    pdate(r.get("date"), p)
                    if not str(r.get("note") or "").strip(): raise E(p + "用途说明必填")
                    c = cents(r.get("amount") or 0)
                    if c <= 0: raise E(p + "金额必须大于零")
                    itot += c; has = True
                    if str(r.get("receipt_no") or "").strip(): nos.append(r["receipt_no"].strip())
                elif m == "quote":
                    if not str(r.get("supplier") or "").strip(): raise E(p + "供应商必填")
                    pdate(r.get("date"), p)
                    if cents(r.get("amount") or 0) <= 0: raise E(p + "报价必须大于零")
            if len(nos) != len(set(nos)): raise E("同一报销单内不能重复使用同一票据号")
            continue
        if v in (None, "", []):
            if f.get("required"): raise E(lab + "必填")
            continue
        if f["type"] == "number":
            c = cents(v)
            if c < 0: raise E(lab + "不能为负数")
            if f.get("money"): amt += c
        if f["type"] == "date": pdate(v, lab)
        if f["type"] == "select" and v not in (f.get("options") or []): raise E(lab + "选项无效")
        if f["type"] == "applink" and not q1("select 1 from apps where id=? and status='approved' and user_id=?", (v, u["id"])):
            raise E("只能关联本人已批准的申请")
    if d.get("start") and d.get("end"):
        s0, e0 = pdate(d["start"], "开始"), pdate(d["end"], "结束")
        if e0 < s0: raise E("结束时间不能早于开始时间")
        d["_days"] = (e0 - s0).days + 1  # 自然日，含首尾
    qs = d.get("quotes") or []
    if qs and d.get("chosen"):
        low = min(qs, key=lambda r: cents(r["amount"]))
        if d["chosen"] not in [r["supplier"] for r in qs]: raise E("拟选供应商必须是报价中的供应商")
        if d["chosen"] != low["supplier"] and not str(d.get("why") or "").strip(): raise E("未选择最低报价供应商，必须说明理由")
    return itot if has else amt

def check_files(t, d, aid):
    for f in t["fields"]:
        if f["type"] == "items" and f.get("mode") == "amount":
            for i, r in enumerate(d.get(f["key"]) or []):
                if str(r.get("reason") or "").strip(): continue
                if not aid or not q1("select 1 from files where app_id=? and item_idx=?", (aid, i)):
                    raise E("第%d条费用明细缺少票据；确无票据请填写「无票原因」" % (i + 1))

def resolve(n, u):
    r = n["rule"]
    if r == "user":
        x = q1("select id from users where id=?", (n.get("user_id"),))
    elif r == "dept_head":
        x = q1("select u.id from users u join user_roles r on r.user_id=u.id where r.role='dept_head' and u.dept_id=? and u.id!=? limit 1", (u["dept_id"], u["id"]))
    else:
        x = q1("select u.id from users u join user_roles r on r.user_id=u.id where r.role=? and u.id!=? limit 1", (n.get("role"), u["id"]))
    if not x: raise E("节点「%s」找不到审批人" % n["name"])
    if x["id"] == u["id"]: raise E("不能审批自己的申请")
    return x["id"]

# ---------- templates ----------
@app.get("/api/templates")
def tpls():
    auth()
    return jsonify([gtpl(x["id"]) for x in q("select id from tpls where active=1")])

def vt(d):
    f, n = d.get("fields") or [], d.get("nodes") or []
    if not (d.get("name") or "").strip(): raise E("模板名称必填")
    ks = [x.get("key") for x in f]
    if not f or not all(ks) or len(set(ks)) != len(ks): raise E("字段标识必须非空且唯一")
    if any(x.get("type") not in TYPES for x in f): raise E("字段类型无效")
    if any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", x["key"]) or not str(x.get("label") or "").strip() for x in f): raise E("字段标识须为字母开头的英文/数字，且名称必填")
    if any(x["type"] == "select" and not x.get("options") for x in f): raise E("单选字段必须配置选项")
    if len({x.get("name") for x in n}) != len(n): raise E("审批节点名称不能重复")
    if len(n) < 2: raise E("至少需要两个顺序审批节点")
    for x in n:
        if not x.get("name") or x.get("rule") not in ("user", "dept_head", "role"): raise E("审批节点配置无效")
        if x["rule"] == "user":
            try: x["user_id"] = int(x.get("user_id"))
            except (TypeError, ValueError): raise E("指定用户 ID 无效")
            if not q1("select 1 from users where id=?", (x["user_id"],)): raise E("指定用户不存在")
        if x["rule"] == "role" and x.get("role") not in ROLES: raise E("审批角色无效")

@app.get("/api/admin/templates")
def atpls():
    auth("admin")
    return jsonify([gtpl(x["id"]) for x in q("select id from tpls")])

@app.post("/api/admin/templates")
def atpl_save():
    u = auth("admin"); d = request.json or {}; vt(d)
    dept = d.get("dept_id") or None
    if d.get("id"):
        db().execute("update tpls set name=?,descr=?,dept_id=?,active=?,fields=?,nodes=?,version=version+1 where id=?",
                     (d["name"], d.get("descr", ""), dept, int(bool(d.get("active"))), json.dumps(d["fields"]), json.dumps(d["nodes"]), d["id"]))
        i = d["id"]
    else:
        i = db().execute("insert into tpls(name,descr,dept_id,active,fields,nodes) values(?,?,?,?,?,?)",
                         (d["name"], d.get("descr", ""), dept, int(bool(d.get("active", 1))), json.dumps(d["fields"]), json.dumps(d["nodes"]))).lastrowid
    rec(None, "admin", u["id"], "template", "保存流程模板 #%s %s" % (i, d["name"]))
    return jsonify(id=i)

# ---------- applications ----------
def submit(aid, t, nodes, amt, u):
    db().execute("begin immediate")
    try:
        c = db().execute("update apps set status='pending',snap=?,amount=?,updated=? where id=? and status='draft'", (json.dumps(dict(t, nodes=nodes)), amt, now(), aid))
        if c.rowcount != 1: raise E("申请状态已变化，请刷新", 409)
        for i, n in enumerate(nodes):
            k = db().execute("insert into tasks(app_id,seq,node,approver_id,status) values(?,?,?,?,?)", (aid, i, n["name"], n["approver_id"], "pending" if i == 0 else "waiting"))
            if i == 0: notify(n["approver_id"], aid, "todo", "您有新的审批任务", "t%d" % k.lastrowid)
        rec(aid, "申请", u["id"], "submit")
        db().execute("commit")
    except BaseException:
        db().execute("rollback"); raise

def newapp(u, tpl_id, title, data, parent=None):
    ts = now()
    return db().execute("insert into apps(no,user_id,dept_id,tpl_id,title,data,created,updated,parent_id) values(?,?,?,?,?,?,?,?,?)",
                        ("AP" + time.strftime("%Y%m%d") + uuid.uuid4().hex[:6].upper(), u["id"], u["dept_id"], tpl_id, title or "(无标题)", json.dumps(data), ts, ts, parent)).lastrowid

@app.post("/api/apps")
def save():
    u = auth(); d = request.json or {}
    t = gtpl(d.get("tpl_id"))
    if not t or not t["active"]: raise E("流程模板不可用")
    title = (d.get("title") or "").strip(); data = d.get("data") or {}; aid = d.get("id")
    if aid:
        ap = q1("select * from apps where id=?", (aid,))
        if not ap or ap["user_id"] != u["id"]: raise E("无权限", 403)
        if ap["status"] != "draft": raise E("仅草稿可修改", 409)
    sub = bool(d.get("submit")); amt = 0; nodes = None
    if sub:
        if not u["confirmed"]: raise E("账号尚待管理员确认部门，暂不能提交")
        if not title: raise E("标题必填")
        amt = check(t, data, u); check_files(t, data, aid)
        nodes = [dict(n, approver_id=resolve(n, u)) for n in t["nodes"]]
    if aid: db().execute("update apps set title=?,data=?,updated=? where id=?", (title, json.dumps(data), now(), aid))
    else: aid = newapp(u, t["id"], title, data)
    if sub: submit(aid, t, nodes, amt, u)
    return jsonify(id=aid)

@app.post("/api/apps/<int:i>/copy")
def copy(i):
    u = auth(); ap = q1("select * from apps where id=?", (i,))
    if not ap or ap["user_id"] != u["id"] or ap["status"] not in ("rejected", "withdrawn"): raise E("仅本人已驳回或已撤回的申请可复制", 409)
    d = json.loads(ap["data"] or "{}"); d.pop("_days", None)
    return jsonify(id=newapp(u, ap["tpl_id"], ap["title"], d, i))

@app.delete("/api/apps/<int:i>")
def delete(i):
    u = auth(); ap = q1("select * from apps where id=?", (i,))
    if not ap or ap["user_id"] != u["id"]: raise E("无权限", 403)
    if ap["status"] != "draft": raise E("已提交的申请不能删除", 409)
    for f in q("select path from files where app_id=?", (i,)):
        try: os.remove(os.path.join(UP, f["path"]))
        except OSError: pass
    db().execute("delete from files where app_id=?", (i,)); db().execute("delete from apps where id=?", (i,))
    return jsonify(ok=1)

@app.get("/api/approved")
def approved():
    u = auth()
    return jsonify(q("select a.id,a.no,a.title from apps a join tpls p on p.id=a.tpl_id where a.user_id=? and a.status='approved' and p.name in ('出差申请','采购申请')", (u["id"],)))

def can_view(u, ap):
    return (ap["user_id"] == u["id"] or q1("select 1 from tasks where app_id=? and approver_id=?", (ap["id"], u["id"]))
            or ("dept_head" in u["roles"] and u["dept_id"] == ap["dept_id"] and ap["status"] != "draft"))

@app.get("/api/apps")
def lst():
    u = auth(); a = request.args; s = a.get("scope", "mine")
    jp, w, p = [], [], []
    if s in ("todo", "done"):
        j = "join tasks t on t.app_id=a.id and t.approver_id=? and t.status=?"
        jp = [u["id"], "pending" if s == "todo" else "done"]
    else:
        j = ""; w.append("a.user_id=?"); p.append(u["id"])
    if a.get("q"): w.append("(a.title like ? or a.no like ?)"); p += ["%" + a["q"] + "%"] * 2
    if a.get("status"): w.append("a.status=?"); p.append(a["status"])
    if a.get("tpl"): w.append("a.tpl_id=?"); p.append(a["tpl"])
    if a.get("from"): w.append("a.created>=?"); p.append(a["from"])
    if a.get("to"): w.append("a.created<=?"); p.append(a["to"] + " 23:59:59")
    base = "from apps a join tpls p on p.id=a.tpl_id %s where %s" % (j, " and ".join(w or ["1"]))
    pg = max(int(a.get("page", 1) or 1), 1)
    tot = q1("select count(distinct a.id) n " + base, jp + p)["n"]
    items = q("select distinct a.id,a.no,a.title,a.amount,a.status,a.updated,p.name tpl_name " + base + " order by a.id desc limit 10 offset ?", jp + p + [(pg - 1) * 10])
    return jsonify(items=items, total=tot)

@app.get("/api/apps/<int:i>")
def detail(i):
    u = auth(); ap = q1("select * from apps where id=?", (i,))
    if not ap or not can_view(u, ap): raise E("申请不存在或无权查看", 404)
    ap["data"] = json.loads(ap["data"] or "{}")
    ap["tpl"] = json.loads(ap["snap"]) if ap["snap"] else gtpl(ap["tpl_id"])
    ap.pop("snap")
    ap["tasks"] = q("select t.*,u.name approver from tasks t join users u on u.id=t.approver_id where app_id=? order by seq", (i,))
    ap["records"] = q("select r.*,u.name uname from records r join users u on u.id=r.user_id where app_id=? order by r.id", (i,))
    ap["files"] = q("select id,name,ts,item_idx,warn from files where app_id=?", (i,))
    ap["linked"] = {}
    for f in ap["tpl"]["fields"]:
        if f["type"] == "applink" and ap["data"].get(f["key"]):
            l = q1("select a.id,a.no,a.title,a.data,p.name tpl from apps a join tpls p on p.id=a.tpl_id where a.id=? and a.user_id=?", (ap["data"][f["key"]], ap["user_id"]))
            if l: l["data"] = json.loads(l["data"]); ap["linked"][f["key"]] = l
    ap["applicant"] = q1("select name from users where id=?", (ap["user_id"],))["name"]
    ap["is_owner"] = ap["user_id"] == u["id"]
    ap["can_act"] = ap["status"] == "pending" and any(t["approver_id"] == u["id"] and t["status"] == "pending" for t in ap["tasks"])
    return jsonify(ap)

def finish(i, st):
    db().execute("update apps set status=?,updated=? where id=?", (st, now(), i))
    db().execute("update tasks set status='cancelled' where app_id=? and status in('pending','waiting')", (i,))

@app.post("/api/apps/<int:i>/act")
def act(i):
    u = auth(); d = request.json or {}; a = d.get("action"); c = (d.get("comment") or "").strip()
    db().execute("begin immediate")
    try:
        ap = q1("select * from apps where id=?", (i,))
        if not ap: raise E("申请不存在", 404)
        if ap["status"] != "pending": raise E("申请状态已变化，请刷新", 409)
        cur = q1("select * from tasks where app_id=? and status='pending'", (i,))
        if a == "withdraw":
            if ap["user_id"] != u["id"]: raise E("无权限", 403)
            finish(i, "withdrawn"); rec(i, "申请", u["id"], "withdraw", c)
            notify(cur["approver_id"], i, "withdrawn", "申请已被撤回：" + ap["title"], "w%d" % cur["id"])
        else:
            if not cur or cur["approver_id"] != u["id"]: raise E("您不是当前节点的审批人", 403)
            if a == "reject":
                if not c: raise E("驳回必须填写理由")
                db().execute("update tasks set status='done' where id=?", (cur["id"],))
                finish(i, "rejected"); rec(i, cur["node"], u["id"], "reject", c)
                notify(ap["user_id"], i, "rejected", "申请已被驳回：" + ap["title"], "r%d" % cur["id"])
            elif a == "approve":
                db().execute("update tasks set status='done' where id=?", (cur["id"],))
                rec(i, cur["node"], u["id"], "approve", c)
                nx = q1("select * from tasks where app_id=? and seq=?", (i, cur["seq"] + 1))
                if nx:
                    db().execute("update tasks set status='pending' where id=?", (nx["id"],))
                    notify(nx["approver_id"], i, "todo", "您有新的审批任务", "t%d" % nx["id"])
                else:
                    db().execute("update apps set status='approved',updated=? where id=?", (now(), i))
                    notify(ap["user_id"], i, "approved", "申请已通过：" + ap["title"], "a%d" % i)
            else:
                raise E("未知操作")
        db().execute("commit")
    except BaseException:
        db().execute("rollback"); raise
    return jsonify(ok=1)

# ---------- attachments ----------
@app.post("/api/apps/<int:i>/files")
def upload(i):
    u = auth(); ap = q1("select * from apps where id=?", (i,))
    if not ap or ap["user_id"] != u["id"]: raise E("无权限", 403)
    if ap["status"] != "draft": raise E("仅草稿可上传附件", 409)
    f = request.files.get("file")
    if not f or not f.filename: raise E("请选择文件")
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".pdf"): raise E("仅支持 JPEG、PNG、PDF")
    raw = f.read()
    if not raw or len(raw) > 10 * 1024 * 1024: raise E("单个文件不能为空且不超过 10MB")
    cnt = q1("select count(*) n,coalesce(sum(size),0) s from files where app_id=?", (i,))
    if cnt["n"] >= 10 or cnt["s"] + len(raw) > 30 * 1024 * 1024: raise E("附件数量(≤10)或总大小(≤30MB)已达上限")
    sha = hashlib.sha256(raw).hexdigest()
    if q1("select 1 from files where app_id=? and sha=?", (i, sha)): raise E("同一申请内不能重复使用同一票据文件")
    other = q1("select a.no from files x join apps a on a.id=x.app_id where x.sha=? and x.app_id!=? limit 1", (sha, i))
    item = request.form.get("item"); item = int(item) if item and item.isdigit() else None
    p = uuid.uuid4().hex + ext
    with open(os.path.join(UP, p), "wb") as fh: fh.write(raw)
    db().execute("insert into files(app_id,name,path,user_id,ts,item_idx,sha,size,warn) values(?,?,?,?,?,?,?,?,?)", (i, f.filename, p, u["id"], now(), item, sha, len(raw), other["no"] if other else None))
    return jsonify(ok=1, warn=other["no"] if other else None)

@app.get("/api/files/<int:i>")
def download(i):
    u = auth(); f = q1("select * from files where id=?", (i,))
    ap = q1("select * from apps where id=?", (f["app_id"],)) if f else None
    if not ap or not can_view(u, ap): raise E("无权访问", 403)
    return send_file(os.path.join(UP, f["path"]), download_name=f["name"])

# ---------- notifications / stats ----------
@app.get("/api/notifs")
def notifs():
    u = auth()
    return jsonify(items=q("select * from notifs where user_id=? order by id desc limit 50", (u["id"],)),
                   unread=q1("select count(*) n from notifs where user_id=? and read=0", (u["id"],))["n"])

@app.post("/api/notifs/<int:i>/read")
def nread(i):
    u = auth()
    db().execute("update notifs set read=1 where id=? and user_id=?", (i, u["id"]))
    return jsonify(ok=1)

@app.get("/api/stats")
def stats():
    u = auth()
    r = dict(mine={x["status"]: x["n"] for x in q("select status,count(*) n from apps where user_id=? group by status", (u["id"],))},
             todo=q1("select count(*) n from tasks where approver_id=? and status='pending'", (u["id"],))["n"])
    if "dept_head" in u["roles"]:
        r["dept"] = {x["status"]: x["n"] for x in q("select status,count(*) n from apps where dept_id=? and status!='draft' group by status", (u["dept_id"],))}
        r["amount"] = q1("select coalesce(sum(amount),0) s from apps where dept_id=? and status='approved'", (u["dept_id"],))["s"]
    return jsonify(r)

# ---------- admin ----------
@app.get("/api/admin/users")
def ausers():
    auth("admin")
    us = q("select id,username,name,email,dept_id,confirmed from users")
    for x in us: x["roles"] = [r["role"] for r in q("select role from user_roles where user_id=?", (x["id"],))]
    return jsonify(us)

@app.post("/api/admin/users/<int:i>")
def auser(i):
    a = auth("admin"); d = request.json or {}
    roles = [r for r in d.get("roles", []) if r in ROLES]
    db().execute("update users set dept_id=?,confirmed=? where id=?", (d.get("dept_id"), int(bool(d.get("confirmed"))), i))
    db().execute("delete from user_roles where user_id=?", (i,))
    for r in set(roles + ["employee"]): db().execute("insert into user_roles values(?,?)", (i, r))
    rec(None, "admin", a["id"], "user", "修改用户 #%d：部门=%s 角色=%s 已确认=%s" % (i, d.get("dept_id"), ",".join(roles), d.get("confirmed")))
    return jsonify(ok=1)

# ---------- seed ----------
def init():
    c = sqlite3.connect(DB); c.executescript(SCHEMA)
    if not c.execute("select 1 from depts").fetchone():
        for n in ("研发部", "市场部", "财务部"): c.execute("insert into depts(name) values(?)", (n,))
        pw = H("password123")
        for un, nm, dp, rs in [("admin", "系统管理员", 1, ["admin"]), ("dev1", "张研发", 1, []), ("devhead", "李研发主管", 1, ["dept_head"]),
                               ("mkt1", "王市场", 2, []), ("mkthead", "赵市场主管", 2, ["dept_head"]), ("fin1", "钱财务", 3, ["finance"]), ("ceo", "孙总", 3, ["boss"])]:
            i = c.execute("insert into users(username,name,email,pw,dept_id,confirmed) values(?,?,?,?,?,1)", (un, nm, un + "@corp.test", pw, dp)).lastrowid
            for r in ["employee"] + rs: c.execute("insert into user_roles values(?,?)", (i, r))
        F = lambda k, l, t="text", req=1, **x: dict(key=k, label=l, type=t, required=req, **x)
        N = lambda n, r, **x: dict(name=n, rule=r, **x)
        dh, fin, boss = N("部门负责人审批", "dept_head"), N("财务审核", "role", role="finance"), N("企业负责人审批", "role", role="boss")
        for nm, ds, fs, ns in [
            ("采购申请", "采购审批", [F("reason", "采购原因", "textarea"), F("need_date", "期望到货日期", "date"),
                                  F("items", "采购明细", "items", mode="qty", min=2), F("quotes", "供应商报价（至少两家）", "items", mode="quote", min=2, alt="single_reason", alt_label="单一来源说明"), F("single_reason", "单一来源说明（仅一家报价时填写）", "textarea", 0),
                                  F("chosen", "拟选供应商", "text"), F("why", "选择理由（未选最低价必填）", "textarea", 0)], [dh, fin, boss]),
            ("出差申请", "差旅审批", [F("from", "出发地点"), F("to", "目的地"), F("start", "开始日期", "date"), F("end", "结束日期", "date"),
                                  F("purpose", "出差目的", "textarea"), F("peers", "同行人员", "text", 0),
                                  F("transport", "交通方式", "select", options=["飞机", "高铁", "自驾", "其他"]), F("budget", "费用预算", "number", money=True)], [dh, fin]),
            ("费用报销", "报销审批", [F("desc", "报销说明", "textarea"), F("link", "关联已批准的出差/采购申请", "applink", 0), F("items", "费用明细", "items", mode="amount", min=3)], [dh, fin]),
            ("请假申请", "自定义流程示例", [F("kind", "请假类型", "select", options=["年假", "病假", "事假"]), F("start", "开始日期", "date"),
                                       F("end", "结束日期", "date"), F("reason", "原因", "textarea")], [dh, boss])]:
            c.execute("insert into tpls(name,descr,fields,nodes) values(?,?,?,?)", (nm, ds, json.dumps(fs), json.dumps(ns)))
    c.commit(); c.close()

@app.get("/")
def index(): return app.send_static_file("index.html")

init()
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
