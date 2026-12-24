from lutris import settings
from lutris.database import categories as categories_db
from lutris.database import schema, sql
from lutris.database.sql import db_cursor
from lutris.migrations import migrate_add_empty_category_description
from lutris.util.test_config import setup_test_environment
from tests._test_pga import DatabaseTester

setup_test_environment()


class MigrateAddDescColumnToCategoryTableTest(DatabaseTester):
    def setUp(self):
        super().setUp()
        self.remove_category_desc_column()

    def remove_category_desc_column(self):
        tablename = "categories"
        column = "desc"
        query = f"ALTER TABLE {tablename} DROP COLUMN {column}"
        with db_cursor(settings.DB_PATH) as cursor:
            cursor.execute(query)

    def has_description_column(self):
        tablename = "categories"
        column = "desc"
        column_query = f"SELECT COUNT(*) AS desc_exist FROM pragma_table_info('{tablename}') WHERE name='{column}'"
        results = sql.db_query(settings.DB_PATH, column_query)
        self.assertGreater(len(results), 0)
        return results[0]["desc_exist"] > 0

    def test_category_migration_adds_empty_desc_column(self):
        sql.db_insert(settings.DB_PATH, "categories", {"name": "Cat1"})
        has_description_column = self.has_description_column()
        self.assertFalse(has_description_column)
        schema.syncdb()
        migrate_add_empty_category_description.migrate()
        has_description_column = self.has_description_column()
        self.assertTrue(has_description_column)
        categories = categories_db.get_categories()
        self.assertGreater(len(categories), 0)
        self.assertIn("desc", categories[0])
        self.assertEqual(categories[0]["desc"], "")
