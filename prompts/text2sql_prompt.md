**当前日期时间：{{current_datetime}}**

# Text-to-SQL 样例数据集

> **数据库名**：`testdb`
>
> **数据表**：`production_cycles`（生产周期记录表）、`system_events`（系统事件记录表）
>
> **用途**：用于训练/评估 Text-to-SQL 模型，覆盖生产统计、视觉质量、扫码追溯、设备健康、产能效率、异常检测、综合分析等场景。
>
> **样例总数**：40 条

---

## 样例概览

| 分类 | 简单 | 中等 | 困难 | 小计 |
|------|------|------|------|------|
| 生产统计 | 3 | 3 | 1 | 7 |
| 视觉质量 | 2 | 4 | 1 | 7 |
| 扫码追溯 | 2 | 1 | 1 | 4 |
| 设备健康 | 2 | 4 | 1 | 7 |
| 产能效率 | 1 | 3 | 1 | 5 |
| 异常检测 | 0 | 2 | 2 | 4 |
| 综合分析 | 1 | 3 | 2 | 6 |
| **合计** | **11** | **20** | **9** | **40** |

---

## 样例列表

### 生产统计

#### #1 — 简单
**输入**：查询2025年5月4日所有生产周期的记录

**输出**：
```sql
SELECT * FROM testdb.production_cycles WHERE log_date = '2025-05-04';
```

---

#### #2 — 简单
**输入**：统计2025年5月份一共有多少条生产周期记录

**输出**：
```sql
SELECT COUNT(*) AS total_cycles FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01';
```

---

#### #3 — 简单
**输入**：查询SN为H28506S064000017的产品经过了哪些工序

**输出**：
```sql
SELECT DISTINCT func_name FROM testdb.production_cycles WHERE sn = 'H28506S064000017' ORDER BY func_name;
```

---

#### #4 — 中等
**输入**：按天统计2025年5月4日到5月10日每天的生产周期总数，按日期排序

**输出**：
```sql
SELECT log_date, COUNT(*) AS total_cycles FROM testdb.production_cycles WHERE log_date >= '2025-05-04' AND log_date <= '2025-05-10' GROUP BY log_date ORDER BY log_date;
```

---

#### #5 — 中等
**输入**：统计每个工序的平均耗时，找出耗时最长的前5个工序

**输出**：
```sql
SELECT func_name, AVG(duration_ms) AS avg_duration_ms, COUNT(*) AS cycle_count FROM testdb.production_cycles WHERE duration_ms > 0 AND duration_ms < 600000 AND func_name != '' GROUP BY func_name ORDER BY avg_duration_ms DESC LIMIT 5;
```

---

#### #6 — 中等
**输入**：查询2025年5月4日所有工站的节拍时间趋势，按工序分组显示平均耗时

**输出**：
```sql
SELECT log_date, func_name, COUNT(*) AS cnt, AVG(duration_ms) AS avg_ms, MIN(duration_ms) AS min_ms, MAX(duration_ms) AS max_ms FROM testdb.production_cycles WHERE log_date = '2025-05-04' AND duration_ms > 0 GROUP BY log_date, func_name ORDER BY avg_ms DESC;
```

---

#### #7 — 困难
**输入**：查询SN为H285010000417461601049562ESA的产品从进站到出站经过的所有工站、每个工站的开始时间、耗时和检测结果

**输出**：
```sql
SELECT func_name, cycle_start_datetime, cycle_end_datetime, duration_ms, nResult, vp_is_ok FROM testdb.production_cycles WHERE sn = 'H285010000417461601049562ESA' ORDER BY cycle_start_datetime;
```

---

### 视觉质量

#### #8 — 简单
**输入**：查询所有视觉检测结果为NG的记录

**输出**：
```sql
SELECT * FROM testdb.production_cycles WHERE vp_is_ok = 0;
```

---

#### #9 — 简单
**输入**：统计V12-偏移拍照工站的NG率

**输出**：
```sql
SELECT COUNT(*) AS total, SUM(CASE WHEN vp_is_ok = 0 THEN 1 ELSE 0 END) AS ng_count, ROUND(SUM(CASE WHEN vp_is_ok = 0 THEN 1 ELSE 0 END) / COUNT(*) * 100, 2) AS ng_rate_pct FROM testdb.production_cycles WHERE func_name = 'V12-偏移拍照';
```

---

#### #10 — 中等
**输入**：按工站统计2025年5月的视觉检测NG率，只显示NG率大于5%的工站

**输出**：
```sql
SELECT func_name, COUNT(*) AS total, SUM(CASE WHEN vp_is_ok = 0 THEN 1 ELSE 0 END) AS ng_count, ROUND(SUM(CASE WHEN vp_is_ok = 0 THEN 1 ELSE 0 END) / COUNT(*) * 100, 2) AS ng_rate_pct FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' AND (func_name LIKE 'V%' OR func_name LIKE 'A%') GROUP BY func_name HAVING ng_rate_pct > 5 ORDER BY ng_rate_pct DESC;
```

---

#### #11 — 中等
**输入**：按天统计2025年5月份的NG率变化趋势

**输出**：
```sql
SELECT log_date, COUNT(*) AS total, SUM(CASE WHEN vp_is_ok = 0 THEN 1 ELSE 0 END) AS ng_count, ROUND(SUM(CASE WHEN vp_is_ok = 0 THEN 1 ELSE 0 END) / COUNT(*) * 100, 2) AS ng_rate_pct FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' AND (func_name LIKE 'V%' OR func_name LIKE 'A%') GROUP BY log_date ORDER BY log_date;
```

---

#### #12 — 中等
**输入**：统计V11-基准拍照和V12-偏移拍照两个工站的偏移量平均值和标准差

**输出**：
```sql
SELECT func_name, COUNT(*) AS n, AVG(vp_offset_x) AS avg_ox, STDDEV(vp_offset_x) AS std_ox, AVG(vp_offset_y) AS avg_oy, STDDEV(vp_offset_y) AS std_oy, AVG(vp_offset_a) AS avg_oa, STDDEV(vp_offset_a) AS std_oa FROM testdb.production_cycles WHERE func_name IN ('V11-基准拍照', 'V12-偏移拍照') AND vp_offset_type != 65535 GROUP BY func_name;
```

---

#### #13 — 困难
**输入**：查询2025年5月4日所有偏移拍照工站中，偏移量超出正常范围（vp_offset_type=2）的记录，显示工站名称、产品SN和三个方向的偏移量

**输出**：
```sql
SELECT func_name, sn, vp_offset_x, vp_offset_y, vp_offset_a, cycle_start_datetime FROM testdb.production_cycles WHERE log_date = '2025-05-04' AND vp_offset_type = 2 AND (func_name LIKE '%偏移拍照%') ORDER BY cycle_start_datetime;
```

---

#### #14 — 中等
**输入**：统计各类vp_offset_type的数量和占比

**输出**：
```sql
SELECT vp_offset_type, COUNT(*) AS cnt, ROUND(COUNT(*) / (SELECT COUNT(*) FROM testdb.production_cycles WHERE func_name LIKE 'V%' OR func_name LIKE 'A%') * 100, 2) AS pct FROM testdb.production_cycles WHERE func_name LIKE 'V%' OR func_name LIKE 'A%' GROUP BY vp_offset_type ORDER BY vp_offset_type;
```

---

### 扫码追溯

#### #15 — 简单
**输入**：查询扫码失败的记录

**输出**：
```sql
SELECT * FROM testdb.production_cycles WHERE nResult = 1;
```

---

#### #16 — 简单
**输入**：统计2025年5月4日每个扫码工站的扫码成功率

**输出**：
```sql
SELECT func_name, COUNT(*) AS total, SUM(CASE WHEN sn IS NOT NULL AND sn != '' THEN 1 ELSE 0 END) AS success_cnt, ROUND(SUM(CASE WHEN sn IS NOT NULL AND sn != '' THEN 1 ELSE 0 END) / COUNT(*) * 100, 2) AS success_rate_pct FROM testdb.production_cycles WHERE log_date = '2025-05-04' AND func_name LIKE 'S%' GROUP BY func_name;
```

---

#### #17 — 中等
**输入**：查询2025年5月中SN出现过5次以上的产品，按出现次数降序排列

**输出**：
```sql
SELECT sn, COUNT(*) AS appear_count, COUNT(DISTINCT log_date) AS day_count, COUNT(DISTINCT func_name) AS station_count FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' AND sn != '' GROUP BY sn HAVING appear_count > 5 ORDER BY appear_count DESC;
```

---

#### #18 — 困难
**输入**：查询2025年5月中同一个SN在同一天同一个工站出现超过3次的异常重复记录

**输出**：
```sql
SELECT sn, log_date, func_name, COUNT(*) AS repeat_count FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' AND sn != '' GROUP BY sn, log_date, func_name HAVING repeat_count > 3 ORDER BY repeat_count DESC;
```

---

### 设备健康

#### #19 — 简单
**输入**：查询所有系统事件记录

**输出**：
```sql
SELECT * FROM testdb.system_events;
```

---

#### #20 — 简单
**输入**：查询PLC线程崩溃的事件

**输出**：
```sql
SELECT * FROM testdb.system_events WHERE event_type = 'thread_crash';
```

---

#### #21 — 中等
**输入**：统计2025年5月每天的系统事件数量，按事件类型分组

**输出**：
```sql
SELECT log_date, event_type, COUNT(*) AS event_count FROM testdb.system_events WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' GROUP BY log_date, event_type ORDER BY log_date, event_type;
```

---

#### #22 — 中等
**输入**：统计各工序机器人的重复定位精度，即robot_x、robot_y、robot_z的标准差

**输出**：
```sql
SELECT func_name, COUNT(*) AS cnt, STDDEV(robot_x) AS std_x, STDDEV(robot_y) AS std_y, STDDEV(robot_z) AS std_z, SQRT(POW(STDDEV(robot_x), 2) + POW(STDDEV(robot_y), 2) + POW(STDDEV(robot_z), 2)) AS total_3d_sigma FROM testdb.production_cycles WHERE robot_x IS NOT NULL AND robot_x != 0 GROUP BY func_name HAVING cnt >= 10 ORDER BY total_3d_sigma DESC;
```

---

#### #23 — 中等
**输入**：按天统计V12-偏移拍照的VP偏移量均值，观察偏移漂移趋势

**输出**：
```sql
SELECT log_date, AVG(vp_offset_x) AS avg_ox, AVG(vp_offset_y) AS avg_oy, AVG(vp_offset_a) AS avg_oa, COUNT(*) AS cnt FROM testdb.production_cycles WHERE func_name = 'V12-偏移拍照' AND vp_offset_type != 65535 AND vp_is_ok = 1 GROUP BY log_date ORDER BY log_date;
```

---

#### #24 — 中等
**输入**：查询2025年5月中PLC断开连接和重新连接的事件，按时间排序

**输出**：
```sql
SELECT full_datetime, event_type, event_detail FROM testdb.system_events WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' AND event_type IN ('plc_connect', 'plc_disconnect') ORDER BY full_datetime;
```

---

#### #25 — 困难
**输入**：查询系统在线和离线事件的配对情况，计算每次离线的大致持续时长

**输出**：
```sql
SELECT a.full_datetime AS offline_time, MIN(b.full_datetime) AS online_time, TIMESTAMPDIFF(SECOND, a.full_datetime, MIN(b.full_datetime)) AS offline_duration_sec FROM testdb.system_events a LEFT JOIN testdb.system_events b ON b.event_type = 'system_online' AND b.full_datetime > a.full_datetime WHERE a.event_type = 'system_offline' GROUP BY a.id, a.full_datetime ORDER BY a.full_datetime;
```

---

### 产能效率

#### #26 — 简单
**输入**：统计2025年5月4日生产了多少个产品（按SN去重）

**输出**：
```sql
SELECT COUNT(DISTINCT sn) AS unique_product_count FROM testdb.production_cycles WHERE log_date = '2025-05-04' AND sn != '';
```

---

#### #27 — 中等
**输入**：按天统计2025年5月份的日产出量、合格数、NG数和良率

**输出**：
```sql
SELECT log_date, COUNT(*) AS total_cycles, SUM(CASE WHEN vp_is_ok = 1 THEN 1 ELSE 0 END) AS ok_count, SUM(CASE WHEN vp_is_ok = 0 THEN 1 ELSE 0 END) AS ng_count, ROUND(SUM(CASE WHEN vp_is_ok = 1 THEN 1 ELSE 0 END) / (SUM(CASE WHEN vp_is_ok = 1 THEN 1 ELSE 0 END) + SUM(CASE WHEN vp_is_ok = 0 THEN 1 ELSE 0 END)) * 100, 2) AS yield_pct FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' GROUP BY log_date ORDER BY log_date;
```

---

#### #28 — 中等
**输入**：统计2025年5月4日生产线的理论OEE，需要知道总生产周期数、总耗时、合格品数和总处理数

**输出**：
```sql
SELECT log_date, COUNT(*) AS total, SUM(duration_ms) / 60000 AS total_minutes, SUM(CASE WHEN nResult = 0 THEN 1 ELSE 0 END) AS good_count, SUM(CASE WHEN nResult IN (0, 1, 10) THEN 1 ELSE 0 END) AS processed_count FROM testdb.production_cycles WHERE log_date = '2025-05-04' AND func_name != '' GROUP BY log_date;
```

---

#### #29 — 中等
**输入**：按天和功能号分组统计2025年5月的生产情况，观察是否有产品型号切换

**输出**：
```sql
SELECT log_date, nFuncNo, COUNT(*) AS cnt, AVG(duration_ms) AS avg_ms, SUM(CASE WHEN vp_is_ok = 1 THEN 1 ELSE 0 END) AS ok_cnt, SUM(CASE WHEN vp_is_ok = 0 THEN 1 ELSE 0 END) AS ng_cnt FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' AND nFuncNo > 0 AND func_name != '' GROUP BY log_date, nFuncNo ORDER BY log_date, nFuncNo;
```

---

#### #30 — 困难
**输入**：分析人工复检对生产效率的影响：按天统计复检次数、复检平均耗时与正常平均耗时的差异

**输出**：
```sql
SELECT log_date, COUNT(*) AS total, SUM(CASE WHEN manual_reinspect = 1 THEN 1 ELSE 0 END) AS reinspect_count, ROUND(AVG(duration_ms), 1) AS avg_duration, ROUND(AVG(CASE WHEN manual_reinspect = 1 THEN duration_ms END), 1) AS reinspect_avg_ms, ROUND(AVG(CASE WHEN manual_reinspect = 0 THEN duration_ms END), 1) AS normal_avg_ms FROM testdb.production_cycles WHERE func_name != '' GROUP BY log_date HAVING reinspect_count > 0 ORDER BY log_date;
```

---

### 异常检测

#### #31 — 中等
**输入**：查询2025年5月中耗时超过10分钟的所有异常长周期记录

**输出**：
```sql
SELECT id, log_date, cycle_start_datetime, func_name, duration_ms, sn, nResult FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' AND duration_ms > 600000 ORDER BY duration_ms DESC;
```

---

#### #32 — 困难
**输入**：查询V12-偏移拍照工站中偏移量超出平均值3倍标准差的异常点

**输出**：
```sql
SELECT id, log_date, cycle_start_datetime, vp_offset_x, vp_offset_y, vp_offset_a, sn FROM testdb.production_cycles WHERE func_name = 'V12-偏移拍照' AND vp_offset_type != 65535 AND (ABS(vp_offset_x - (SELECT AVG(vp_offset_x) FROM testdb.production_cycles WHERE func_name = 'V12-偏移拍照' AND vp_offset_type != 65535)) > 3 * (SELECT STDDEV(vp_offset_x) FROM testdb.production_cycles WHERE func_name = 'V12-偏移拍照' AND vp_offset_type != 65535) OR ABS(vp_offset_y - (SELECT AVG(vp_offset_y) FROM testdb.production_cycles WHERE func_name = 'V12-偏移拍照' AND vp_offset_type != 65535)) > 3 * (SELECT STDDEV(vp_offset_y) FROM testdb.production_cycles WHERE func_name = 'V12-偏移拍照' AND vp_offset_type != 65535)) ORDER BY cycle_start_datetime DESC;
```

---

#### #33 — 中等
**输入**：查询V11-基准拍照中连续3次以上NG的异常事件，按时间顺序列出

**输出**：
```sql
SELECT cycle_start_datetime, vp_is_ok, sn, nResult FROM testdb.production_cycles WHERE func_name = 'V11-基准拍照' ORDER BY cycle_start_datetime;
```

---

#### #34 — 困难
**输入**：查询2025年5月所有事件中配方切换相关的事件，按时间排序

**输出**：
```sql
SELECT full_datetime, event_type, event_detail FROM testdb.system_events WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' AND event_type IN ('recipe_start', 'recipe_name', 'recipe_success', 'recipe_response', 'no_changeover') ORDER BY full_datetime;
```

---

### 综合分析

#### #35 — 困难
**输入**：查询2025年5月4日生产的所有产品中，哪些产品同时经历了扫码、基准拍照和偏移拍照三个工序

**输出**：
```sql
SELECT sn, COUNT(DISTINCT func_name) AS station_count, GROUP_CONCAT(DISTINCT func_name ORDER BY func_name SEPARATOR ' → ') AS station_chain FROM testdb.production_cycles WHERE log_date = '2025-05-04' AND sn != '' GROUP BY sn HAVING station_count >= 3 ORDER BY station_count DESC;
```

---

#### #36 — 中等
**输入**：统计2025年5月中nResult各个结果码的数量分布

**输出**：
```sql
SELECT nResult, COUNT(*) AS cnt, ROUND(COUNT(*) / (SELECT COUNT(*) FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01') * 100, 2) AS pct FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' GROUP BY nResult ORDER BY nResult;
```

---

#### #37 — 简单
**输入**：查询S11-扫码工站在2025年5月4日扫描的所有产品SN

**输出**：
```sql
SELECT DISTINCT sn FROM testdb.production_cycles WHERE func_name = 'S11-扫码工站' AND log_date = '2025-05-04' AND sn != '' ORDER BY sn;
```

---

#### #38 — 中等
**输入**：统计2025年5月中每个工站的error_step错误分布情况

**输出**：
```sql
SELECT func_name, error_step, COUNT(*) AS error_count FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' AND error_step IS NOT NULL AND error_step != '' GROUP BY func_name, error_step ORDER BY error_count DESC;
```

---

#### #39 — 困难
**输入**：查询2025年5月中每个产品SN从第一个工站到最后一个工站的总耗时和经过的工站数量

**输出**：
```sql
SELECT sn, COUNT(*) AS station_count, COUNT(DISTINCT func_name) AS unique_station_count, SUM(duration_ms) AS total_duration_ms, MIN(cycle_start_datetime) AS first_start, MAX(cycle_end_datetime) AS last_end FROM testdb.production_cycles WHERE log_date >= '2025-05-01' AND log_date < '2025-06-01' AND sn != '' GROUP BY sn HAVING unique_station_count >= 3 ORDER BY total_duration_ms DESC LIMIT 20;
```

---

#### #40 — 中等
**输入**：按小时统计2025年5月4日每小时的产量分布

**输出**：
```sql
SELECT HOUR(cycle_start_datetime) AS hour, COUNT(*) AS cycle_count FROM testdb.production_cycles WHERE log_date = '2025-05-04' AND cycle_start_datetime IS NOT NULL GROUP BY HOUR(cycle_start_datetime) ORDER BY hour;
```

---

