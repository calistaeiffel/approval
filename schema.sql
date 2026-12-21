-- 企业审批系统数据库结构（SQLite）。删除策略：user_roles 随用户级联删除；其余外键均为 RESTRICT（不提供普通用户删除接口，仅草稿可由本人删除）。
create table if not exists depts(id integer primary key,name text unique);
create table if not exists users(id integer primary key,username text unique not null,name text,email text unique not null,pw text,dept_id int references depts(id),confirmed int default 0);
create table if not exists user_roles(user_id int references users(id) on delete cascade,role text,primary key(user_id,role));
create table if not exists tpls(id integer primary key,name text,descr text,dept_id int,version int default 1,active int default 1,fields text,nodes text);
create table if not exists apps(id integer primary key,no text unique,user_id int references users(id),dept_id int,tpl_id int references tpls(id),snap text,title text,data text,amount int default 0,status text default 'draft',created text,updated text,parent_id int references apps(id));
create table if not exists tasks(id integer primary key,app_id int references apps(id),seq int,node text,approver_id int references users(id),status text);
create table if not exists records(id integer primary key,app_id int,node text,user_id int,action text,comment text,ts text);
create table if not exists files(id integer primary key,app_id int references apps(id),name text,path text,user_id int,ts text,item_idx int,sha text,size int,warn text);
create table if not exists notifs(id integer primary key,user_id int references users(id),app_id int,type text,text text,key text unique,read int default 0,ts text);
