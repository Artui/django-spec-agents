from __future__ import annotations

from pydantic import ConfigDict
from pydantic.alias_generators import to_camel

# A key the format does not name is a newer recipe or a mistake, and either must not be dropped.
RECIPE_CONFIG = ConfigDict(extra="forbid", alias_generator=to_camel, populate_by_name=True)
