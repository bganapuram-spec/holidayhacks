# PHP output lets SQL text run as PHP code

`sqlparse.format(sql, output_format='php')` turns a SQL statement into a PHP snippet that assigns the statement to a variable, using a double-quoted PHP string.

PHP treats some text inside double-quoted strings as code. If the SQL contains something like `$name` or `${expr}`, PHP evaluates it when the generated snippet runs, instead of keeping it as plain text. Someone who controls part of the SQL can use this to read variables or run their own code.

To reproduce:

```python
import sqlparse
print(sqlparse.format("SELECT '${expr}'", output_format='php'))
```

The output is `$sql = "SELECT '${expr}'";`, and PHP evaluates `${expr}`.

## Expected behavior

- Text from the SQL statement always stays plain text when PHP runs the snippet, wherever it appears in the statement.
- A dollar sign that comes from the SQL is written as `\$` in the generated string.
- The generated variable names, such as `$sql` and `$sql2`, still work as PHP variables.
- The existing handling of backslashes and quotes still works.
- Python output does not change.
