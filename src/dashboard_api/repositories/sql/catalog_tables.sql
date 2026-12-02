-- Tables Cristal can query and when each was last changed (Source data freshness).
-- {schemas} is a list of :s0, :s1 … placeholders, one per configured catalog.schema.
SELECT lower(concat_ws('.', table_catalog, table_schema, table_name)) AS name, last_altered
FROM system.information_schema.tables
WHERE lower(concat_ws('.', table_catalog, table_schema)) IN ({schemas})
