# -*- coding: utf-8 -*-
"""从字典生成 CRUD 脚手架：实体 + 仓储 SQL + 接口 + 前端表单"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'fmg-mes-dict', 'scripts'))
try:
    import meslib as M
except ImportError:  # 兼容从仓库根目录直接运行
    _d = os.path.dirname(os.path.abspath(__file__))
    _found = None
    while True:
        _p = os.path.join(_d, 'skills', 'fmg-mes-dict', 'scripts')
        if os.path.isdir(_p):
            _found = _p
            break
        _parent = os.path.dirname(_d)
        if _parent == _d:
            break
        _d = _parent
    if _found:
        sys.path.insert(0, _found)
    import meslib as M


def repo(name):
    t = M.get(name)
    tn = M.short(t['table'])
    pk = [c['name'] for c in t['columns'] if c['pk']] or ['Id']
    pk = pk[0]
    cs = [c['name'] for c in t['columns'] if not c['identity'] and c['name'] != pk]
    has_del = any(c['name'] == 'IsDeleted' for c in t['columns'])
    insert = 'INSERT INTO [%s] (%s)\nVALUES (%s);\nSELECT SCOPE_IDENTITY();' % (
        tn, ', '.join('[%s]' % c for c in cs), ', '.join('@' + c for c in cs))
    update = 'UPDATE [%s]\nSET %s\nWHERE [%s] = @%s;' % (
        tn, ',\n    '.join('[%s] = @%s' % (c, c) for c in cs), pk, pk)
    where = ' AND [IsDeleted] = 0' if has_del else ''
    return '''// 由 fmg-mes-scaffold 依据数据库字典生成，列名与类型取自 HSMES_FengMei_SH_MP
public static class %(tn)sSql
{
    public const string GetByKey = @"
SELECT *
FROM [%(tn)s]
WHERE [%(pk)s] = @%(pk)s%(where)s;";

    public const string Paged = @"
SELECT *
FROM [%(tn)s]
WHERE 1 = 1%(where)s
  /* 可选过滤：%(filters)s */
ORDER BY [%(pk)s] DESC
OFFSET @offset ROWS FETCH NEXT @size ROWS ONLY;";

    public const string Insert = @"
%(insert)s";

    public const string Update = @"
%(update)s";

    public const string SoftDelete = @"
UPDATE [%(tn)s] SET [IsDeleted] = 1, [ModifyTime] = GETDATE()
WHERE [%(pk)s] = @%(pk)s;
";
}''' % dict(tn=tn, pk=pk, where=where, insert=insert, update=update,
             filters=' | '.join('%s : %s' % (c['name'], c['comment']) for c in t['columns']
                                if c['name'].endswith('Code') and c['name'] != pk)[:200])


def controller(name):
    t = M.get(name)
    tn = M.short(t['table'])
    cls = tn
    return '''[ApiController]
[Route("api/%(route)s")]
public class %(cls)sController : ControllerBase
{
    private readonly I%(cls)sService _svc;
    public %(cls)sController(I%(cls)sService svc) => _svc = svc;

    /// <summary>按主键查询 %(comment)s</summary>
    [HttpGet("{id:long}")]
    public Task<%(cls)s> Get(long id) => _svc.GetAsync(id);

    /// <summary>分页查询（带关键词与时间范围）</summary>
    [HttpGet]
    public Task<PagedResult<%(cls)s>> List([FromQuery] QueryParam q) => _svc.ListAsync(q);

    /// <summary>新增</summary>
    [HttpPost]
    public Task<long> Create([FromBody] %(cls)s dto) => _svc.CreateAsync(dto);

    /// <summary>修改</summary>
    [HttpPut]
    public Task Update([FromBody] %(cls)s dto) => _svc.UpdateAsync(dto);

    /// <summary>逻辑删除（不物理删除，保留追溯）</summary>
    [HttpDelete("{id:long}")]
    public Task Delete(long id) => _svc.DeleteAsync(id);
}''' % dict(route=tn.replace('_', '/').lower(), cls=cls, comment=t['comment'])


def form(name):
    t = M.get(name)
    rows = []
    for c in t['columns']:
        if c['name'] in ('Id', 'IsDeleted', 'CreaterID', 'CreateTime', 'ModifierID', 'ModifyTime', 'CreaterName', 'ModifierName'):
            continue
        ty = (c['type'] or '').lower()
        sem = M.col_semantics(c)
        if sem:
            ctrl = '<select v-model="form.%s">%s</select>' % (
                c['name'], ''.join('<option value="%s">%s</option>' % (k, v) for k, v in sem.items()))
        elif ty == 'bit':
            ctrl = '<input type="checkbox" v-model="form.%s" />' % c['name']
        elif ty in ('datetime', 'datetime2', 'date'):
            ctrl = '<input type="datetime-local" v-model="form.%s" />' % c['name']
        elif ty in ('int', 'bigint', 'smallint', 'tinyint', 'decimal', 'numeric', 'float', 'money'):
            ctrl = '<input type="number" v-model.number="form.%s" />' % c['name']
        elif (c['type'] or '').lower() in ('text', 'ntext'):
            ctrl = '<textarea v-model="form.%s" rows="3"></textarea>' % c['name']
        else:
            ctrl = '<input type="text" v-model="form.%s" maxlength="%s" />' % (
                c['name'], c['len'] if str(c['len']).isdigit() and int(c['len']) < 4000 else '')
        rows.append('    <label>%s%s<small>%s｜%s%s</small>%s</label>' % (
            c['name'], '' if not c['nullable'] else '（可空）',
            c['type'], c['comment'],
            ('｜长度 %s' % c['len']) if str(c['len']).isdigit() and int(c['len']) < 4000 else '', ctrl))
    return '<template>\n  <form class="mes-form" @submit.prevent="save">\n%s\n    <button type="submit">保存</button>\n  </form>\n</template>' % '\n'.join(rows)


SKILL = "fmg-mes-scaffold"

INCIDENTS = [
    ("表名不存在",
     "运行提示字典中无此表", "重要",
     "`python skills/fmg-mes-dict/scripts/mes.py search 关键词` 找正确表名后重跑", "开发", "24 小时内"),
    ("生成的实体类缺字段",
     "实体字段比库里少", "提示",
     "字典未同步：重新生成 data_dict.json 后再生成脚手架", "IT", "记入周报"),
    ("生成内容混在一起无法直接用",
     "输出里同时有实体 / 仓储 / 表单", "提示",
     "用 `--part entity`（或 repo/controller/form）分开生成", "开发", "当场处理"),
]


def _triage(argv):
    """异常处置：懒加载 skillkit（保持脚本顶层只依赖标准库）。"""
    shared = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "_shared")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import skillkit as K
    kw = None
    for i, v in enumerate(argv):
        if v == "--issue" and i + 1 < len(argv):
            kw = argv[i + 1]
        elif v.startswith("--issue="):
            kw = v.split("=", 1)[1]
    K.triage(INCIDENTS, skill=SKILL, issue=kw)
    return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'triage':
        _triage(sys.argv[2:])
        return
    if len(sys.argv) == 1:
        print('# fmg-mes-scaffold · 可执行脚本')
        print()
        print('## 能力')
        print('按真实字典生成实体 / 仓储 SQL / 控制器 / Vue 表单骨架；只读字典，不连数据库。')
        print()
        print('## 用法')
        print('`scaffold.py <表名> [--part entity|repo|controller|form] [--lang csharp|ts|python|java]`')
        return
    ap = argparse.ArgumentParser(description='从字典生成 CRUD 脚手架')
    ap.add_argument('table')
    ap.add_argument('--part', default='all', choices=['all', 'entity', 'repo', 'controller', 'form'])
    ap.add_argument('--lang', default='csharp', choices=['csharp', 'ts', 'python', 'java'])
    a = ap.parse_args()
    out = []
    if a.part in ('all', 'entity'):
        out.append('// ---------- ENTITY ----------\n' + M.entity(a.table, lang=a.lang))
    if a.part in ('all', 'repo'):
        out.append('// ---------- REPOSITORY SQL ----------\n' + repo(a.table))
    if a.part in ('all', 'controller'):
        out.append('// ---------- CONTROLLER ----------\n' + controller(a.table))
    if a.part in ('all', 'form'):
        out.append('<!-- ---------- FORM (Vue3) ---------- -->\n' + form(a.table))
    print('\n\n'.join(out))


if __name__ == '__main__':
    main()
