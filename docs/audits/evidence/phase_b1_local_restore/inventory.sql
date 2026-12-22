\pset tuples_only on
\pset format unaligned
\pset fieldsep '|'
SELECT 'SCHEMA', n.nspname, n.nspname, pg_get_userbyid(n.nspowner), COALESCE(n.nspacl::text,'')
FROM pg_namespace n
WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%'
UNION ALL
SELECT 'RELATION', n.nspname, c.relname || ' [' || c.relkind::text || ']', pg_get_userbyid(c.relowner), COALESCE(c.relacl::text,'')
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%'
UNION ALL
SELECT 'FUNCTION', n.nspname, p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')', pg_get_userbyid(p.proowner), COALESCE(p.proacl::text,'')
FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
WHERE n.nspname NOT IN ('pg_catalog','information_schema')
UNION ALL
SELECT 'TYPE', n.nspname, t.typname, pg_get_userbyid(t.typowner), ''
FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND t.typtype IN ('e','c','d','r') AND t.typname NOT LIKE '\_%'
UNION ALL
SELECT 'CONSTRAINT', n.nspname, c.conname || ' on ' || cls.relname, pg_get_userbyid(cls.relowner), ''
FROM pg_constraint c JOIN pg_class cls ON cls.oid=c.conrelid JOIN pg_namespace n ON n.oid=cls.relnamespace
WHERE n.nspname NOT IN ('pg_catalog','information_schema')
UNION ALL
SELECT 'TRIGGER', n.nspname, t.tgname || ' on ' || c.relname, pg_get_userbyid(c.relowner), ''
FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND NOT t.tgisinternal
UNION ALL
SELECT 'EXTENSION', e.extname, e.extname || ' ' || e.extversion, pg_get_userbyid(e.extowner), ''
FROM pg_extension e
ORDER BY 1,2,3;
SELECT 'COUNTS' AS section;
SELECT 'schemas', count(*) FROM pg_namespace WHERE nspname NOT IN ('pg_catalog','information_schema') AND nspname NOT LIKE 'pg_toast%';
SELECT 'relations', count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%';
SELECT 'functions', count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema');
SELECT 'types', count(*) FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND t.typtype IN ('e','c','d','r') AND t.typname NOT LIKE '\_%';
SELECT 'constraints', count(*) FROM pg_constraint c JOIN pg_class cls ON cls.oid=c.conrelid JOIN pg_namespace n ON n.oid=cls.relnamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema');
SELECT 'triggers', count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND NOT t.tgisinternal;
SELECT 'extensions', count(*) FROM pg_extension;
SELECT 'customers', count(*) FROM app_schema.customers;
SELECT 'orders', count(*) FROM app_schema.orders;
SELECT 'daily_summary', count(*) FROM reporting_schema.daily_summary;
SELECT 'order_seq_last_value', last_value FROM app_schema.order_seq;