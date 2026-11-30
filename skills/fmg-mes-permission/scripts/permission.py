# -*- coding: utf-8 -*-
"""菜单/按钮权限分析。

口径来源：``skills/fmg-mes-permission/SKILL.md``

* 菜单权限存在 `SYS_Menu.ButtonCodes` 这样的**逗号拼接串**里，判断必须
  `',' + MenuButtonCodes + ',' LIKE '%,code,%'`，直接 `LIKE '%code%'` 会误命中子串；
* `MenuButton.Code` 与 `SYS_Router.RouterName` 都要求全局唯一，
  重复会导致「勾了没反应」；
* 菜单不显示有 4 类原因：没配、配错、父级隐藏、路由不存在。
"""
import argparse
import os
import sys

_d = os.path.dirname(os.path.abspath(__file__))
while True:
    _p = os.path.join(_d, "skills", "_shared")
    if os.path.isdir(_p):
        sys.path.insert(0, _p)
        break
    _parent = os.path.dirname(_d)
    if _parent == _d:
        break
    _d = _parent

import skillkit as K  # noqa: E402

SKILL = "fmg-mes-permission"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("菜单看不到", "`hidden --user` 命中或 `matrix` 显示无权限", "重要", "1) 查角色-菜单映射；2) 检查父级是否被隐藏；3) 三者缺一都会看不到", "IT", "24 小时内"),
    ("按钮无权限", "`matrix` 有页面权限但无按钮编码", "重要", "补按钮权限编码并重新登录生效", "IT", "24 小时内"),
    ("RouterName 重复", "`routes` 输出重复 RouterName", "重要", "重命名（前端路由与后端编码要同步改），否则跳转错页", "IT", "24 小时内"),
    ("父级隐藏导致子级不可见", "`codes` 中父节点 Marked=隐藏", "提示", "沿权限链向上逐级确认，只改子节点无效", "IT", "记入周报"),
    ("权限编码含空格 / 全角字符", "`codes` 里编码前后有空白", "提示", "清洗编码，同步更新已分配的角色数据", "数据管理员", "记入周报"),
]

SQL_MENU = """
SELECT m.ID AS Id, m.ParentID, m.MenuName, m.RouterName,
       STUFF((SELECT ',' + b.Code
              FROM SYS_MenuButton b
              WHERE b.MenuID = m.ID AND b.IsDeleted = 0
              FOR XML PATH('')), 1, 1, '') AS MenuButtonCodes,
       m.Status AS IsVisible,
       m.Sort AS SortIndex
FROM SYS_Menu m
WHERE m.IsDeleted = 0
ORDER BY m.ParentID, m.Sort;
"""

SQL_BUTTON = """
SELECT ID AS Id, MenuID AS MenuId, Code, Name AS ButtonName, Sort, IsDeleted
FROM SYS_MenuButton
WHERE IsDeleted = 0;
"""


def cmd_codes(args):
    rows = K.read_rows(args.csv)
    code_col = K.column(rows, "MenuButtonCodes", "ButtonCodes", "Codes")
    label_col = None
    for name in ("MenuName", "Menu", "RouterName"):
        try:
            label_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    issues = []
    table = []
    for row in rows:
        raw = str(K.field(row, code_col, default="")).strip()
        label = str(K.field(row, label_col, default="-")) if label_col else "-"
        codes = [c.strip() for c in raw.split(",") if c.strip()]
        table.append([label, str(len(codes)), ", ".join(codes) or "-"])
        if "\u3000" in raw or " " in raw:
            issues.append([label, "含空格", "拼接串里出现空格，LIKE 匹配会失配"])
        if len(set(codes)) != len(codes):
            issues.append([label, "编码重复", raw])
        if "|" in raw or ";" in raw:
            issues.append([label, "分隔符混用", "统一用英文逗号"])
    print(f"# 菜单按钮编码（{len(rows)} 个菜单）")
    print()
    print(K.md(table[:30], ["菜单", "编码数", "编码"]) if table else "（无数据）")
    print()
    print(f"## 问题（{len(issues)} 条）")
    print()
    print(K.md(issues[:20], ["菜单", "问题", "详情"]) if issues else "编码串格式正常。")
    print()
    print("> 判断权限必须 `',' + MenuButtonCodes + ',' LIKE '%,code,%'`，否则 `edit` 会命中 `editAll`。")
    return 0


def cmd_routes(args):
    rows = K.read_rows(args.csv)
    id_col = K.column(rows, "Id")
    parent_col = None
    for name in ("ParentID", "ParentId", "Parent"):
        try:
            parent_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    router_col = None
    for name in ("RouterName", "RouteName", "Path"):
        try:
            router_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    name_col = None
    for name in ("MenuName", "Name", "Title"):
        try:
            name_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    issues = []
    if router_col:
        counter = {}
        for row in rows:
            key = str(K.field(row, router_col, default="")).strip()
            if key:
                counter[key] = counter.get(key, 0) + 1
        for key, count in counter.items():
            if count > 1:
                issues.append([key, "RouterName 重复", str(count)])
    ids = {str(K.field(row, id_col, default="")).strip() for row in rows}
    if parent_col:
        for row in rows:
            parent = str(K.field(row, parent_col, default="")).strip()
            if parent and parent not in {"0", "空", "NULL"} and parent not in ids:
                issues.append([str(K.field(row, name_col, default="-")) if name_col else "-",
                               "父级不存在", parent])
    print(f"# 路由树检查（{len(rows)} 个节点）")
    print()
    if parent_col and name_col:
        depth = {}
        by_id = {str(K.field(r, id_col, default="")).strip(): r for r in rows}
        for key, row in by_id.items():
            level, cur, guard = 0, row, 0
            while parent_col and guard < 20:
                parent = str(K.field(cur, parent_col, default="")).strip()
                if not parent or parent in {"0", "空", "NULL"} or parent not in by_id:
                    break
                cur = by_id[parent]
                level += 1
                guard += 1
            depth.setdefault(level, []).append(str(K.field(row, name_col, default="-")))
        table = [[f"第 {level} 层", str(len(items)), ", ".join(items[:8])] for level, items in sorted(depth.items())]
        print(K.md(table, ["层级", "节点数", "示例"]))
        print()
    print(f"## 问题（{len(issues)} 条）")
    print()
    print(K.md(issues[:20], ["节点", "问题", "详情"]) if issues else "路由树结构正常。")
    return 0


def cmd_matrix(args):
    rows = K.read_rows(args.csv)
    user_col = None
    for name in ("UserName", "User", "Account"):
        try:
            user_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    menu_col = None
    for name in ("MenuName", "Menu"):
        try:
            menu_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    perm_col = None
    for name in ("ButtonCodes", "MenuButtonCodes", "Permissions"):
        try:
            perm_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    if not user_col or not perm_col:
        K.fail("CSV 需要用户列与权限列")
    matrix = {}
    menus = []
    for row in rows:
        user = str(K.field(row, user_col, default="")).strip()
        menu = str(K.field(row, menu_col, default="-")).strip() if menu_col else "-"
        if menu not in menus:
            menus.append(menu)
        matrix.setdefault(user, {})[menu] = str(K.field(row, perm_col, default="")).strip()
    header = ["用户"] + menus[:12]
    table = []
    for user, perms in matrix.items():
        table.append([user] + [(perms.get(menu) or "-")[:16] for menu in menus[:12]])
    print(f"# 权限矩阵（{len(matrix)} 用户 × {len(menus)} 菜单）")
    print()
    print(K.md(table[:30], header))
    if len(menus) > 12:
        print(f"\n> 仅显示前 12 个菜单（共 {len(menus)} 个）。")
    return 0


def cmd_hidden(args):
    user = args.user or "<用户名>"
    print(f"# 菜单不显示排查 · {user}")
    print()
    print("按顺序排除 4 类原因：")
    print()
    print(K.md([
        ["1", "没有配权限", "`SYS_RoleMenu` 里没有该角色×菜单记录"],
        ["2", "配了但拼错", "`',' + MenuButtonCodes + ',' LIKE '%,code,%'` 匹配不到"],
        ["3", "父级被隐藏", "`IsVisible = 0` 会连带隐藏整棵子树"],
        ["4", "路由不存在", "`RouterName` 在前端路由表里没有对应组件"],
    ], ["步", "原因", "确认方法"]))
    print()
    print("## 排查 SQL")
    print()
    print("```sql")
    print(f"""-- 该用户实际拥有的菜单与按钮
SELECT m.Id, m.MenuName, m.RouterName, m.IsVisible, m.MenuButtonCodes, rm.ButtonCodes AS Granted
FROM SYS_User u
JOIN SYS_UserRole ur ON ur.UserId = u.Id
JOIN SYS_RoleMenu rm ON rm.RoleId = ur.RoleId
JOIN SYS_Menu m ON m.Id = rm.MenuId
WHERE u.UserName = '{user}' AND m.IsDeleted = 0
ORDER BY m.ParentID, m.SortIndex;""")
    print("```")
    print()
    print("> 先看 `IsVisible`，再看 `Granted` 是否为空，最后才怀疑前端。")
    return 0


def cmd_sql(args):
    if args.pack in ("all", "menu"):
        K.sql_block("菜单取数", SQL_MENU,
                    ["`SYS_Menu` 没有 `MenuButtonCodes`/`IsVisible`/`SortIndex`，按钮码由 `SYS_MenuButton` 聚合得出。"])
    if args.pack in ("all", "button"):
        K.sql_block("按钮取数", SQL_BUTTON)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="permission", description="菜单/按钮权限分析")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("codes", help="按钮编码串格式检查")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_codes)

    p = sub.add_parser("routes", help="路由树与 RouterName 唯一性")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_routes)

    p = sub.add_parser("matrix", help="用户×菜单权限矩阵")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_matrix)

    p = sub.add_parser("hidden", help="菜单不显示排查")
    p.add_argument("--user", default=None)
    p.set_defaults(func=cmd_hidden)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "检查菜单按钮编码串、路由树完整性、RouterName 唯一性，生成用户×菜单权限矩阵，"
            "并给出菜单不显示的 4 类排查路径。",
            [
                ("codes --csv menu.csv", "编码串格式", "离线"),
                ("routes --csv menu.csv", "路由树/唯一性", "离线"),
                ("matrix --csv grant.csv", "权限矩阵", "离线"),
                ("hidden --user zhangsan", "不显示排查", "需取数"),
                ("sql [--pack menu|button]", "打印取数 SQL", "需取数"),
            ],
            tables=["SYS_Menu", "SYS_MenuButton", "SYS_RoleMenu", "SYS_UserRole", "SYS_Router"],
            notes=["按钮编码必须用逗号包裹后 LIKE 匹配，直接包含匹配会误命中。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
