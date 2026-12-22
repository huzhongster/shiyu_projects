-- 0002 给技能表补搜索与排序用的复合索引

CREATE INDEX ix_skills_sequence ON skills (sequence);
CREATE INDEX ix_skills_cat_seq ON skills (category, sequence);
CREATE INDEX ix_installations_created ON installations (created_at DESC);
