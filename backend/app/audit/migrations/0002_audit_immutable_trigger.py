from django.db import migrations

# ADR-012: even a bug, a shell session or a stray SQL statement cannot rewrite history.
# (TRUNCATE is deliberately not blocked here: it is a maintenance operation, not an application path.)
CREATE = """
CREATE FUNCTION audit_auditlog_block_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_auditlog rows are immutable (% blocked)', TG_OP USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER audit_auditlog_immutable
BEFORE UPDATE OR DELETE ON audit_auditlog
FOR EACH ROW EXECUTE FUNCTION audit_auditlog_block_change();
"""

DROP = """
DROP TRIGGER IF EXISTS audit_auditlog_immutable ON audit_auditlog;
DROP FUNCTION IF EXISTS audit_auditlog_block_change();
"""


class Migration(migrations.Migration):
    dependencies = [("audit", "0001_initial")]
    operations = [migrations.RunSQL(CREATE, reverse_sql=DROP)]
