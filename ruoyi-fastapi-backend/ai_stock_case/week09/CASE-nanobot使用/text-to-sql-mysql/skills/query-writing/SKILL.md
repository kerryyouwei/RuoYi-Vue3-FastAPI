---
name: query-writing
description: "Write and execute read-only SQL queries to answer user questions about the MySQL database"
---

# Query Writing Skill (MySQL)

## When to Use
- User asks a question that requires querying the database
- User wants to analyze, count, aggregate, or compare data

## Workflow

### Step 1: Understand the Question
- Identify what tables and columns are needed
- If unsure about schema, read the `schema-exploration` skill first

### Step 2: Write the Query
- Start simple, then add complexity
- Use JOINs when data spans multiple tables
- MySQL specifics:
  - Date functions: `DATE_FORMAT`, `DATE_SUB`, `CURDATE()`
  - Pagination: `LIMIT n OFFSET m` (always LIMIT large result sets)
  - Group + aggregate: `GROUP BY` with `COUNT/SUM/AVG/MAX/MIN`
  - Only full group by: non-aggregated columns must appear in GROUP BY

### Step 3: Execute and Verify
- Run with `query_db(sql="...")`
- If it returns `SQL Error: ...`, read the message, fix the query, retry
- Verify the result answers the question; refine if needed

### Step 4: Answer
- Present results as a table or bullet list
- Mention the tables/conditions used; respond in the user's language
