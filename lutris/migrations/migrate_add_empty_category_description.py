"""Update any NULL 'desc' fields in the category table to empty string"""

from lutris import settings
from lutris.database import sql
from lutris.database.categories import get_categories
from lutris.util.log import logger


def migrate():
    """Add an empty description to categories whose description is NULL"""

    for category_dict in get_categories():
        if "id" not in category_dict or "desc" not in category_dict:
            continue
        if category_dict["desc"] is None:
            sql.db_update(
                settings.DB_PATH,
                "categories",
                {
                    "desc": "",
                },
                {"id": category_dict["id"]},
            )
            logger.info(
                'Added empty description to category "%s" (id=%d)', category_dict.get("name", ""), category_dict["id"]
            )
