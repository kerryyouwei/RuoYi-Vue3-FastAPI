---
name: schema-exploration
description: "Explore MySQL database schema -- list tables, examine columns and relationships"
---

# Schema Exploration Skill (MySQL)

## When to Use
- User asks about available tables or data structure
- Before writing any query (always explore schema first)
- When you need to understand table relationships

## Workflow
1. List all tables:
   `query_db(sql="SHOW TABLES")`
   或带表注释: `query_db(sql="SELECT table_name, table_comment FROM information_schema.tables WHERE table_schema = DATABASE()")`
2. Examine columns of a table:
   `query_db(sql="SHOW FULL COLUMNS FROM TableName")`
   或 `query_db(sql="DESCRIBE TableName")`
3. Check row counts of relevant tables:
   `query_db(sql="SELECT table_name, table_rows FROM information_schema.tables WHERE table_schema = DATABASE()")`
4. Identify primary/foreign keys and relationships from column names and comments
5. Summarize the schema for the user

## Tips
- MySQL uses backticks for identifiers: `` SELECT * FROM `sys_user` ``
- Use `information_schema` for metadata queries (portable and rich)
- Chinese comments are common in RuoYi-style databases (`table_comment`/`column_comment`), use them to understand business meaning
