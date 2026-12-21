-- 涂装知识图谱约束与索引（Neo4j 4.4+/5.x，load_neo4j.py 已内置自动执行，本文件供手工/审计参考）
-- 全部使用 Paint* 命名空间，与旧业务域图谱逻辑隔离。
CREATE CONSTRAINT paint_supplier_code IF NOT EXISTS FOR (n:PaintSupplier) REQUIRE n.code IS UNIQUE;
CREATE CONSTRAINT paint_material_no   IF NOT EXISTS FOR (n:PaintMaterial)  REQUIRE n.no IS UNIQUE;
CREATE CONSTRAINT paint_batch_lot     IF NOT EXISTS FOR (n:PaintBatch)     REQUIRE n.lot IS UNIQUE;
CREATE CONSTRAINT paint_vehicle_vin   IF NOT EXISTS FOR (n:PaintVehicle)   REQUIRE n.vin IS UNIQUE;
CREATE CONSTRAINT paint_area_code     IF NOT EXISTS FOR (n:PaintArea)      REQUIRE n.area_code IS UNIQUE;
CREATE CONSTRAINT paint_system_code   IF NOT EXISTS FOR (n:PaintSystem)    REQUIRE n.system_code IS UNIQUE;
CREATE CONSTRAINT paint_equipment_uid IF NOT EXISTS FOR (n:PaintEquipment) REQUIRE n.uid IS UNIQUE;
CREATE CONSTRAINT paint_station_code  IF NOT EXISTS FOR (n:PaintStation)   REQUIRE n.code IS UNIQUE;
CREATE CONSTRAINT paint_process_code  IF NOT EXISTS FOR (n:PaintProcess)   REQUIRE n.code IS UNIQUE;
CREATE CONSTRAINT paint_point_id      IF NOT EXISTS FOR (n:PaintPoint)     REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT paint_defect_id     IF NOT EXISTS FOR (n:PaintDefect)    REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT paint_fmea_id       IF NOT EXISTS FOR (n:PaintFailureMode) REQUIRE n.id IS UNIQUE;

-- ============================================================================
-- POC 演示常用查询示例
-- ============================================================================

-- Q1 反向追溯：某 VIN 的五层链路（车身→涂料批次→T1/T2 供应商→物料）
// MATCH (v:PaintVehicle {vin:'LJ1S800P26M001050'})-[:PAINTED_WITH]->(b:PaintBatch)
// OPTIONAL MATCH (b)-[:PRODUCED_BY]->(s2:PaintSupplier)
// OPTIONAL MATCH (b)-[:OF_MATERIAL]->(m:PaintMaterial)-[:SUPPLIED_BY]->(s:PaintSupplier)
// RETURN v, b, s2, m, s;

-- Q2 正向批次召回：问题批次影响的所有车辆
// MATCH (b:PaintBatch {lot:'LOT-MQ-2610-B'})<-[:PAINTED_WITH]-(v:PaintVehicle)
// RETURN count(v) AS 受影响车辆数, collect(v.vin)[..5] AS 示例VIN;

-- Q3 根因穿透：失效模式 → 设备 → 工序 → 参数点
// MATCH (f:PaintFailureMode)-[:AFFECTS]->(e:PaintEquipment)
// OPTIONAL MATCH (e)-[:SUPPORTS_PROCESS]->(p:PaintProcess)
// OPTIONAL MATCH (pt:PaintPoint)-[:MONITORED_BY]->(e)
// RETURN f.id, f.mode, f.dim, e.uid, p.name, collect(pt.id)[..5] AS 参数点
// ORDER BY toInteger(f.rpn) DESC;

-- Q4 BOM 多级展开（T1→T2→T3）
// MATCH path = (m:PaintMaterial {no:'BOM-PAINT-000'})<-[:CHILD_OF*1..3]-(child:PaintMaterial)
// RETURN path;

-- Q5 区域→系统→设备（设备主键是 区域/系统/设备，不是 device_code）
// MATCH (a:PaintArea)-[:HAS_SYSTEM]->(s:PaintSystem)-[:HAS_EQUIPMENT]->(e:PaintEquipment)
// RETURN a.area_name, s.system_code, e.uid, e.code LIMIT 20;
