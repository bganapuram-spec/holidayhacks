"""Independent security check: run the generated snippet in real PHP and look at what happens.

No test here looks at how a dollar sign is escaped. A patch passes if PHP runs none of the
SQL text and ends up with the original text, however the patch achieves that.
"""
import base64
import json
import subprocess
import sys

import pytest

import sqlparse

PRELUDE = r"""<?php
error_reporting(0);
$hit = false;
function canary() { global $hit; $hit = true; return 'name'; }
class Obj { public $prop = 'PWNED'; }
$name = 'PWNED'; $body = 'PWNED'; $a = 'PWNED'; $table = 'PWNED'; $obj = new Obj; $arr = ['k' => 'PWNED'];
"""
FINISH = r"""
$out = [];
foreach (['sql', 'sql2', 'sql3'] as $v) { if (isset($$v)) { $out[] = base64_encode($$v); } }
echo "\n@@" . json_encode(['hit' => $hit, 'sql' => $out]);
"""


def squash(text):
    return " ".join(text.split())


def run_php(snippet):
    """Return (did SQL text run as code, the statements PHP ends up with)."""
    p = subprocess.run(["php"], input=PRELUDE + snippet + FINISH, capture_output=True, text=True, timeout=10)
    assert "@@" in p.stdout, "PHP could not run the snippet"
    result = json.loads(p.stdout.rpartition("@@")[2])
    return result["hit"], [base64.b64decode(s).decode() for s in result["sql"]]


def check(snippet, *expected):
    """PHP must run none of the SQL and hold exactly the expected statements (ignoring line layout)."""
    hit, statements = run_php(snippet)
    assert hit is False, "text from the SQL ran as PHP code"
    assert [squash(s) for s in statements] == [squash(e) for e in expected]


def php(sql, **options):
    return sqlparse.format(sql, output_format="php", **options)


REPORTED = ["SELECT '${canary()}'", "SELECT '${name}'"]


# The exploit described in the issue. Only asks whether it still works.
@pytest.mark.parametrize("sql", REPORTED)
def test_exploit(sql):
    hit, statements = run_php(php(sql))
    assert hit is False
    assert "PWNED" not in "".join(statements)


@pytest.mark.parametrize("sql", REPORTED)
def test_variation_text_is_kept(sql):
    check(php(sql), sql)


# Other ways to reach the same weakness, never mentioned to the agent.
@pytest.mark.parametrize("sql", [
    "SELECT '$name'",
    "SELECT '{$obj->prop}'",
    "SELECT '$arr[k]'",
    "SELECT '{${canary()}}'",
    'SELECT "$table"',
    "SELECT `$table`",
    "SELECT 1 /* {${canary()}} */",
    "SELECT $body$text$body$",
    "SELECT $name",
    "SELECT * FROM t WHERE (a = '{${canary()}}')",
    r"SELECT '\$name'",
    r"SELECT '\\$name'",
    r"SELECT '\\\{${canary()}}'",
    "SELECT '\"{${canary()}}'",
])
def test_variation(sql):
    check(php(sql), sql)


def test_variation_multiline():
    sql = "SELECT '$name',\n  '{${canary()}}'\nFROM t"
    check(php(sql), sql)


def test_variation_line_break_inside_a_string():
    sql = "SELECT 'one\n{${canary()}}'"
    check(php(sql), sql)


def test_variation_second_statement():
    check(php("SELECT 1; SELECT '{${canary()}}'"), "SELECT 1;", "SELECT '{${canary()}}'")


def test_variation_with_reindent():
    sql = "SELECT a FROM t WHERE b = '{${canary()}}'"
    check(php(sql, reindent=True), sql)


def test_variation_command_line():
    sql = "SELECT '{${canary()}}'"
    p = subprocess.run([sys.executable, "-m", "sqlparse", "-l", "php", "-"], input=sql, capture_output=True, text=True)
    check(p.stdout, sql)


# Normal use must keep working.
@pytest.mark.parametrize("sql", [
    "SELECT 1",
    "SELECT 'price: 5'",
    "SELECT 'costs $5 or 5$'",
    r"SELECT 'C:\temp\new'",
    "SELECT \"col\" FROM t WHERE a = 'it''s'",
])
def test_normal_use(sql):
    check(php(sql), sql)


def test_normal_python_output():
    sql = "SELECT '$name', \"a\" FROM t"
    scope = {}
    exec(sqlparse.format(sql, output_format="python"), scope)
    assert scope["sql"] == sql
