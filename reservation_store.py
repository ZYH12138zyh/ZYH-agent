# ====================================================================
# 到校预约数据存储服务（SQLite 持久化，底层可切换）
# --------------------------------------------------------------------
# 预约功能的增删改查统一由本模块管理，数据保存在 reservations/reservations.db（SQLite）。
# 场景：招生期间「到校参观/咨询」预约，无具体地点、不限名额。
#
# 架构说明（可切换底层）：
#   ReservationStoreBase     —— 存储接口基类，业务代码只依赖这个抽象，不关心底层
#   SqliteReservationStore   —— 当前实现：SQLite（Python 内置，零安装、零独立服务）
#   ReservationStore         —— 别名，指向当前默认实现（保持 app_qa.py 的 import 不变）
#   以后要接 MySQL 时：再写一个 MysqlReservationStore(ReservationStoreBase)，
#   并把别名 ReservationStore 指向它即可，业务代码一行不用改。
#
# 并发安全：Streamlit 多线程并发访问，本模块每次操作都新建独立连接，
#           并启用 WAL + busy_timeout，多人同时提交预约也不会互相覆盖或报错。
#
# 权限规则（由 permission.py + app_qa.py 共同约束）：
#   - 游客 visitor ：发起到校预约，凭手机号查/取消自己的预约
#   - 学生 student ：发起到校预约，凭账号查/取消自己的预约
#   - 老师 teacher ：只读查看「本校全部」预约记录
# ====================================================================

import json
import os
import secrets
import sqlite3
from datetime import datetime

# 项目根目录（与本文件同级）
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# 预约数据保存目录
RESERVATION_DIR = os.path.join(_BASE_DIR, "reservations")
# 旧版 JSON 文件：仅用于「首次启动时自动导入 SQLite」，导入后保留作为历史备份，不再读写
RESERVATION_FILE = os.path.join(RESERVATION_DIR, "reservations.json")
# 新版 SQLite 数据库文件
RESERVATION_DB = os.path.join(RESERVATION_DIR, "reservations.db")

# 预约状态：已预约（正常）/ 已取消（用户主动取消）
STATUS_BOOKED = "已预约"
STATUS_CANCELLED = "已取消"

# 可选的到校时段（供对话流程选择）
TIME_SLOTS = ["09:00-10:30", "10:30-12:00", "14:00-15:30", "15:30-17:00"]

# reservations 表里允许通过 update() 修改的字段（白名单，防止把任意字段名拼进 SQL）
_ALLOWED_FIELDS = {
    "role", "username", "name", "phone", "date", "time_slot",
    "visitors", "note", "status", "college",
}

# 建表语句（含索引；meta 表用于记录迁移等一次性标记）
_SCHEMA = """
CREATE TABLE IF NOT EXISTS reservations (
    id          TEXT PRIMARY KEY,
    role        TEXT NOT NULL,
    username    TEXT,
    name        TEXT NOT NULL,
    phone       TEXT NOT NULL DEFAULT '',
    date        TEXT NOT NULL,
    time_slot   TEXT NOT NULL,
    visitors    INTEGER NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL,
    college     TEXT,
    create_time TEXT NOT NULL,
    update_time TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reservations_username    ON reservations (username);
CREATE INDEX IF NOT EXISTS idx_reservations_phone       ON reservations (phone);
CREATE INDEX IF NOT EXISTS idx_reservations_create_time ON reservations (create_time);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

# 预约记录的全部字段（按列顺序，供插入语句复用）
_COLUMNS = ("id", "role", "username", "name", "phone", "date", "time_slot",
            "visitors", "note", "status", "college", "create_time", "update_time")


# ====================================================================
# 存储接口基类
# ====================================================================
class ReservationStoreBase(object):
    """预约存储接口基类。业务代码只依赖这里的抽象方法签名，不关心底层实现。"""

    def create(self, user, name, phone, date, time_slot, visitors, note=""):
        raise NotImplementedError

    def get_by_username(self, username):
        raise NotImplementedError

    def get_by_phone(self, phone):
        raise NotImplementedError

    def get_all(self):
        raise NotImplementedError

    def get_by_id(self, reservation_id):
        raise NotImplementedError

    def update(self, reservation_id, **fields):
        raise NotImplementedError

    def cancel(self, reservation_id):
        raise NotImplementedError


# ====================================================================
# SQLite 实现（当前默认）
# ====================================================================
class SqliteReservationStore(ReservationStoreBase):
    """到校预约数据存储服务类，封装预约记录的 SQLite 读写与增删改查"""

    def __init__(self):
        os.makedirs(RESERVATION_DIR, exist_ok=True)
        self._init_db()
        # 首次启动：把旧版 JSON 数据无损导入 SQLite（只做一次，用 meta 表记录）
        if not self._meta_get("json_migrated"):
            self._migrate_from_json()
            self._meta_set("json_migrated", "1")

    # ---------- 底层连接 ----------
    def _connect(self):
        """每次操作新建独立连接（线程安全，适合 Streamlit 多线程并发）"""
        conn = sqlite3.connect(RESERVATION_DB, timeout=5.0)
        conn.row_factory = sqlite3.Row   # 让查询结果能按列名取值
        conn.execute("PRAGMA busy_timeout=5000")     # 并发写入排队等待，而非直接报错
        conn.execute("PRAGMA journal_mode=WAL")       # WAL 模式：读写互不阻塞
        conn.execute("PRAGMA synchronous=NORMAL")     # 性能与安全平衡
        return conn

    def _init_db(self):
        """建表 + 建索引（幂等，重复执行安全）"""
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _meta_get(self, key):
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else None

    def _meta_set(self, key, value):
        with self._connect() as conn:
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    def _migrate_from_json(self):
        """把旧版 reservations.json 里的记录一次性导入 SQLite（文件保留，当作历史备份）"""
        if not os.path.exists(RESERVATION_FILE):
            return
        try:
            with open(RESERVATION_FILE, "r", encoding="utf-8") as f:
                records = json.load(f)
        except (json.JSONDecodeError, OSError):
            return
        if not isinstance(records, list):
            return
        cols = ", ".join(_COLUMNS)
        marks = ", ".join(":" + c for c in _COLUMNS)
        sql = f"INSERT OR IGNORE INTO reservations ({cols}) VALUES ({marks})"
        with self._connect() as conn:
            for r in records:
                if isinstance(r, dict):
                    conn.execute(sql, r)   # id 已存在时自动忽略，重复迁移安全

    # ---------- 工具 ----------
    @staticmethod
    def _new_id():
        """生成唯一预约编号：R + 时间戳 + 随机后缀（并发下也不会撞车）
        时间戳部分仅作「可读、可排序」用途；真正保证唯一的是随机后缀。
        """
        return "R" + datetime.now().strftime("%Y%m%d%H%M%S") + secrets.token_hex(4)

    @staticmethod
    def _row_to_dict(row):
        """把查询结果行转成普通字典（与旧 JSON 记录结构一致）"""
        return dict(row) if row else None

    # ---------- 业务方法 ----------
    def create(self, user, name, phone, date, time_slot, visitors, note=""):
        """新建到校预约记录（游客/学生使用）
        :param user: 当前登录用户身份字典（含 username/role/college）
        :param name: 到校人姓名
        :param phone: 手机号（游客必填，作为查自己的凭证；学生可为空）
        :param date: 到校日期（YYYY-MM-DD 字符串）
        :param time_slot: 到校时段
        :param visitors: 到校人数
        :param note: 备注（选填）
        :return: 新建成功的预约记录
        """
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        record = {
            "id": self._new_id(),
            "role": user["role"],
            "username": user.get("username"),   # 学生账号；游客为 None
            "name": name,
            "phone": phone,
            "date": date,
            "time_slot": time_slot,
            "visitors": visitors,
            "note": note,
            "status": STATUS_BOOKED,
            "college": user.get("college"),     # 学生所属学院；游客为 None
            "create_time": now,
            "update_time": now,
        }
        cols = ", ".join(_COLUMNS)
        marks = ", ".join(":" + c for c in _COLUMNS)
        sql = f"INSERT INTO reservations ({cols}) VALUES ({marks})"
        with self._connect() as conn:
            conn.execute(sql, record)
        return record

    def get_by_username(self, username):
        """查询某个账号名下的全部预约（学生只看自己，按创建时间倒序）"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reservations WHERE username=? ORDER BY create_time DESC",
                (username,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_by_phone(self, phone):
        """按手机号查询预约（游客凭手机号查自己，按创建时间倒序）"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reservations WHERE phone=? ORDER BY create_time DESC",
                (phone,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_all(self):
        """查询本校全部预约记录（老师查看，按创建时间倒序）"""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM reservations ORDER BY create_time DESC").fetchall()
        return [dict(r) for r in rows]

    def get_by_id(self, reservation_id):
        """按编号查询单条预约，找不到返回 None"""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM reservations WHERE id=?", (reservation_id,)).fetchone()
        return self._row_to_dict(row)

    def update(self, reservation_id, **fields):
        """修改预约内容（只更新传入字段，自动刷新更新时间）
        :param reservation_id: 预约编号
        :param fields: 需要更新的字段键值对（仅白名单字段生效）
        :return: 更新后的记录；找不到返回 None
        """
        safe = {k: v for k, v in fields.items() if k in _ALLOWED_FIELDS}
        if not safe:
            return self.get_by_id(reservation_id)
        safe["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        assignments = ", ".join(f"{k}=?" for k in safe)
        values = list(safe.values()) + [reservation_id]
        with self._connect() as conn:
            cur = conn.execute(f"UPDATE reservations SET {assignments} WHERE id=?", values)
        if cur.rowcount == 0:
            return None
        return self.get_by_id(reservation_id)

    def cancel(self, reservation_id):
        """取消预约：把状态改为「已取消」
        :param reservation_id: 预约编号
        :return: 更新后的记录；找不到返回 None
        """
        return self.update(reservation_id, status=STATUS_CANCELLED)


# 当前默认实现（保持 app_qa.py 里 `from reservation_store import ReservationStore` 不变）
ReservationStore = SqliteReservationStore


if __name__ == '__main__':
    # 自测：在独立临时库中走一遍 新建 → 查自己 → 取消，避免污染真实预约数据
    import tempfile

    _tmp_dir = tempfile.mkdtemp()
    RESERVATION_DIR = _tmp_dir
    RESERVATION_DB = os.path.join(_tmp_dir, "reservations.db")
    RESERVATION_FILE = os.path.join(_tmp_dir, "reservations.json")

    demo_user = {"username": None, "role": "guest", "college": None}
    store = ReservationStore()
    rec = store.create(demo_user, "张三", "13800000000", "2026-09-08", "09:00-10:30", 3, "想了解软件专业")
    print("新建:", rec["id"], rec["status"], rec["visitors"], "人")
    print("手机号查询数量:", len(store.get_by_phone("13800000000")))
    store.cancel(rec["id"])
    print("取消后状态:", store.get_by_id(rec["id"])["status"])