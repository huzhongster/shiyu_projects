-- 知识图谱约束与索引（Neo4j 4.4+/5.x，load_neo4j.py 已内置自动执行，本文件供手工/审计参考）
CREATE CONSTRAINT supplier_code IF NOT EXISTS FOR (n:Supplier) REQUIRE n.code IS UNIQUE;
CREATE CONSTRAINT material_no   IF NOT EXISTS FOR (n:Material)  REQUIRE n.no IS UNIQUE;
CREATE CONSTRAINT batch_lot     IF NOT EXISTS FOR (n:Batch)     REQUIRE n.lot IS UNIQUE;
CREATE CONSTRAINT vehicle_vin   IF NOT EXISTS FOR (n:Vehicle)   REQUIRE n.vin IS UNIQUE;
CREATE CONSTRAINT station_code  IF NOT EXISTS FOR (n:Station)   REQUIRE n.code IS UNIQUE;
CREATE CONSTRAINT equipment_code IF NOT EXISTS FOR (n:Equipment) REQUIRE n.code IS UNIQUE;
CREATE CONSTRAINT point_id      IF NOT EXISTS FOR (n:Point)     REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT defect_id     IF NOT EXISTS FOR (n:Defect)    REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT fmea_id       IF NOT EXISTS FOR (n:FailureMode) REQUIRE n.id IS UNIQUE;

-- ============================================================================
-- POC 演示常用查询示例
-- ============================================================================

-- Q1 反向追溯：某 VIN 的五层链路（车辆→批次→T2供应商；螺栓→表面处理 T3）
// MATCH (v:Vehicle {vin:'LJ1S800A26M001050'})-[:ASSEMBLED_WITH]->(b:Batch)
// OPTIONAL MATCH (b)-[:PRODUCED_BY]->(s2:Supplier)
// OPTIONAL MATCH (b)-[:OF_MATERIAL]->(m:Material)-[:SUPPLIED_BY]->(s:Supplier)
// RETURN v, b, s2, m, s;

-- Q2 正向批次召回：问题批次影响的所有车辆
// MATCH (b:Batch {lot:'LOT-2610-B'})<-[:ASSEMBLED_WITH]-(v:Vehicle)
// RETURN count(v) AS 受影响车辆数, collect(v.vin)[..5] AS 示例VIN;

-- Q3 根因穿透：失效模式 → 设备 → 工位
// MATCH (f:FailureMode)-[:AFFECTS]->(e:Equipment)-[:INSTALLED_AT]->(s:Station)
// RETURN f.id, f.mode, f.dim, e.code, s.code ORDER BY toInteger(f.rpn) DESC;

-- Q4 BOM 多级展开（T1→T2→T3）
// MATCH path = (m:Material {no:'BOM-LF-000'})<-[:CHILD_OF*1..3]-(child:Material)
// RETURN path;
