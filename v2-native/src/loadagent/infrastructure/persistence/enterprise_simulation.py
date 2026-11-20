"""Private compact enterprise simulation store, inside the existing task root."""

import sqlite3

SCHEMA = """
CREATE TABLE orders(id TEXT PRIMARY KEY,at REAL NOT NULL,at_text TEXT NOT NULL,quantity INTEGER,lane TEXT NOT NULL,source_key TEXT NOT NULL UNIQUE);
CREATE INDEX orders_at ON orders(at);
CREATE INDEX orders_lane ON orders(lane,at);
CREATE TABLE vehicles(id TEXT PRIMARY KEY,lane TEXT NOT NULL,arrived_at REAL NOT NULL);
CREATE INDEX vehicles_at ON vehicles(arrived_at);
CREATE TABLE loads(id TEXT PRIMARY KEY,vehicle_id TEXT UNIQUE NOT NULL,lane TEXT NOT NULL,start REAL NOT NULL,loaded_at REAL NOT NULL,departed_at REAL NOT NULL,quantity INTEGER NOT NULL);
CREATE INDEX loads_start ON loads(start);
CREATE INDEX loads_depart ON loads(departed_at);
CREATE TABLE allocations(load_id TEXT NOT NULL,order_id TEXT NOT NULL,first_piece INTEGER NOT NULL,quantity INTEGER NOT NULL,first_cell INTEGER NOT NULL,PRIMARY KEY(load_id,order_id));
CREATE INDEX allocations_order ON allocations(order_id,first_piece);
CREATE TABLE observations(seq INTEGER PRIMARY KEY,at REAL UNIQUE NOT NULL,at_text TEXT NOT NULL,arrived INTEGER NOT NULL,pending INTEGER NOT NULL,loading INTEGER NOT NULL,loaded INTEGER NOT NULL,departed INTEGER NOT NULL,arrived_orders INTEGER NOT NULL,quarantined_orders INTEGER NOT NULL);
PRAGMA user_version=1;
"""


def create(path):
    if path.exists():
        raise ValueError("企业仿真库必须使用新路径")
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    return db


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
