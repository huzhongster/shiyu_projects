# -*- coding: utf-8 -*-
"""
Neo4j 知识图谱灌入脚本（纯标准库，零依赖）
==========================================
通过 Neo4j HTTP 事务端点（/db/{db}/tx/commit）批量创建节点与关系，
读取 output/neo4j/*.csv（由 generate_data.py 生成）。

用法：
    python load_neo4j.py --uri http://localhost:7474 --user neo4j --password <pwd> [--db neo4j]

图谱模型（全部使用 Paint* 命名空间，与旧业务域图谱隔离）：
    (:PaintVehicle)-[:PAINTED_WITH]->(:PaintBatch)-[:PRODUCED_BY]->(:PaintSupplier)
    (:PaintMaterial)-[:CHILD_OF]->(:PaintMaterial)   BOM 多级层级
    (:PaintMaterial)-[:SUPPLIED_BY]->(:PaintSupplier)
    (:PaintArea)-[:HAS_SYSTEM]->(:PaintSystem)-[:HAS_EQUIPMENT]->(:PaintEquipment)
    (:PaintProcess)-[:HAS_STATION]->(:PaintStation)-[:HAS_POINT?]…
    (:PaintPoint)-[:MEASURED_AT]->(:PaintStation)
    (:PaintPoint)-[:MONITORED_BY]->(:PaintEquipment)
    (:PaintEquipment)-[:SUPPORTS_PROCESS]->(:PaintProcess)
    (:PaintDefect)-[:OCCURRED_ON]->(:PaintVehicle)
    (:PaintFailureMode)-[:AFFECTS]->(:PaintEquipment)
"""

import argparse
import base64
import csv
import json
import os
import sys
import urllib.request
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
GRAPH_DIR = os.path.join(HERE, '..', 'output', 'neo4j')

# 节点定义：(label, 文件, 主键列, 主键属性)
NODES = [
    ('PaintSupplier',    'node_supplier.csv',  'code', 'code'),
    ('PaintMaterial',    'node_material.csv',  'no',   'no'),
    ('PaintBatch',       'node_batch.csv',     'lot',  'lot'),
    ('PaintVehicle',     'node_vehicle.csv',   'vin',  'vin'),
    ('PaintArea',        'node_area.csv',      'area_code', 'area_code'),
    ('PaintSystem',      'node_system.csv',    'system_code', 'system_code'),
    ('PaintEquipment',   'node_equipment.csv', 'uid',  'uid'),
    ('PaintStation',     'node_station.csv',   'code', 'code'),
    ('PaintProcess',     'node_process.csv',   'code', 'code'),
    ('PaintPoint',       'node_point.csv',     'id',   'id'),
    ('PaintDefect',      'node_defect.csv',    'id',   'id'),
    ('PaintFailureMode', 'node_fmea.csv',      'id',   'id'),
]

# 关系定义：(文件, 起点label, 起点key列, 关系类型, 终点label, 终点key列)
RELS = [
    ('rel_bom_child.csv',          'PaintMaterial',    'child_no',     'CHILD_OF',         'PaintMaterial', 'parent_no'),
    ('rel_mat_supplier.csv',       'PaintMaterial',    'material_no',  'SUPPLIED_BY',      'PaintSupplier', 'supplier_code'),
    ('rel_batch_supplier.csv',     'PaintBatch',       'lot',          'PRODUCED_BY',      'PaintSupplier', 'supplier_code'),
    ('rel_veh_batch.csv',          'PaintVehicle',     'vin',          'PAINTED_WITH',     'PaintBatch',    'lot'),
    ('rel_area_system.csv',        'PaintArea',        'area_code',    'HAS_SYSTEM',       'PaintSystem',   'system_code'),
    ('rel_system_equipment.csv',   'PaintSystem',      'system_code',  'HAS_EQUIPMENT',    'PaintEquipment', 'equipment'),
    ('rel_process_station.csv',    'PaintProcess',     'process_code', 'HAS_STATION',      'PaintStation',  'station'),
    ('rel_point_station.csv',      'PaintPoint',       'point_id',     'MEASURED_AT',      'PaintStation',  'station'),
    ('rel_point_equipment.csv',    'PaintPoint',       'point_id',     'MONITORED_BY',     'PaintEquipment', 'equipment'),
    ('rel_equipment_process.csv',  'PaintEquipment',   'equipment',    'SUPPORTS_PROCESS', 'PaintProcess',  'process_code'),
    ('rel_defect_vehicle.csv',     'PaintDefect',      'defect_id',    'OCCURRED_ON',      'PaintVehicle',  'vin'),
    ('rel_fmea_equipment.csv',     'PaintFailureMode', 'fm_id',        'AFFECTS',          'PaintEquipment', 'equipment_id'),
]

# Batch → Material 关系直接从节点 CSV 派生
DERIVED_RELS = [
    ('node_batch.csv', 'PaintBatch', 'lot', 'OF_MATERIAL', 'PaintMaterial', 'material_no'),
]

# 各 label 的主键属性名（与 NODES 定义一致）
KEY_PROP = {'PaintSupplier': 'code', 'PaintMaterial': 'no', 'PaintBatch': 'lot',
            'PaintVehicle': 'vin', 'PaintArea': 'area_code', 'PaintSystem': 'system_code',
            'PaintEquipment': 'uid', 'PaintStation': 'code', 'PaintProcess': 'code',
            'PaintPoint': 'id', 'PaintDefect': 'id', 'PaintFailureMode': 'id'}

BATCH = 2000


class Neo4jHttp:
    def __init__(self, uri, user, password, db):
        self.url = '%s/db/%s/tx/commit' % (uri.rstrip('/'), db)
        token = base64.b64encode(('%s:%s' % (user, password)).encode()).decode()
        self.headers = {'Authorization': 'Basic ' + token, 'Content-Type': 'application/json'}

    def run(self, statement, params=None):
        payload = {'statements': [{'statement': statement, 'parameters': params or {}}]}
        req = urllib.request.Request(self.url, data=json.dumps(payload).encode('utf-8'),
                                     method='POST', headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                body = json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            raise RuntimeError('HTTP %s: %s' % (e.code, e.read().decode('utf-8', 'replace')[:500]))
        if body.get('errors'):
            raise RuntimeError('Cypher 错误: %s' % json.dumps(body['errors'], ensure_ascii=False)[:500])
        return body


def read_csv(path):
    with open(path, encoding='utf-8') as f:
        return list(csv.DictReader(f))


def batches(rows, n):
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--uri', default='http://localhost:7474')
    ap.add_argument('--user', default='neo4j')
    ap.add_argument('--password', required=True)
    ap.add_argument('--db', default='neo4j')
    ap.add_argument('--dir', default=GRAPH_DIR)
    args = ap.parse_args()

    db = Neo4jHttp(args.uri, args.user, args.password, args.db)

    print('[1/3] 创建唯一性约束 ...')
    for label, key in [('PaintSupplier', 'code'), ('PaintMaterial', 'no'), ('PaintBatch', 'lot'),
                       ('PaintVehicle', 'vin'), ('PaintArea', 'area_code'), ('PaintSystem', 'system_code'),
                       ('PaintEquipment', 'uid'), ('PaintStation', 'code'), ('PaintProcess', 'code'),
                       ('PaintPoint', 'id'), ('PaintDefect', 'id'), ('PaintFailureMode', 'id')]:
        db.run('CREATE CONSTRAINT %s_%s IF NOT EXISTS FOR (n:%s) REQUIRE n.%s IS UNIQUE'
               % (label.lower(), key, label, key))

    print('[2/3] 创建节点 ...')
    for label, fname, key_col, key_prop in NODES:
        rows = read_csv(os.path.join(args.dir, fname))
        stmt = ('UNWIND $rows AS row MERGE (n:%s {%s: row.%s}) SET n += row.props'
                % (label, key_prop, key_col))
        count = 0
        for chunk in batches(rows, BATCH):
            params = {'rows': [{key_col: r[key_col], 'props': {k: v for k, v in r.items() if k != key_col}}
                               for r in chunk]}
            db.run(stmt, params)
            count += len(chunk)
        print('  :%-12s %-28s %6d 个' % (label, fname, count))

    print('[3/3] 创建关系 ...')
    for fname, a_label, a_col, rtype, b_label, b_col in RELS + DERIVED_RELS:
        rows = [r for r in read_csv(os.path.join(args.dir, fname))
                if r.get(a_col) and r.get(b_col)]
        stmt = ('UNWIND $rows AS row MATCH (a:%s {%s: row.a}), (b:%s {%s: row.b}) MERGE (a)-[:%s]->(b)'
                % (a_label, KEY_PROP[a_label], b_label, KEY_PROP[b_label], rtype))
        count = 0
        for chunk in batches(rows, BATCH):
            db.run(stmt, {'rows': [{'a': r[a_col], 'b': r[b_col]} for r in chunk]})
            count += len(chunk)
        print('  -[:%-16s]-> %-28s %6d 条' % (rtype, fname, count))

    print('知识图谱灌入完成。')


if __name__ == '__main__':
    main()
