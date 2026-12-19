# data 目录

存放 skill 脚本的输入/输出数据文件：

- `sample.csv` / `sample.json`：写入脚本的示例输入格式。
- 查询脚本导出的 CSV 结果（`query_data.py ... --csv data/out.csv`）默认建议写到此目录。
- 动态生成的临时数据文件。

> 本目录内容不应包含敏感生产数据；示例文件仅用于演示格式。
