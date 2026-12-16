"""Runtime settings (env vars). No account ids or ARNs in code: everything comes from the stack's environment."""

from __future__ import annotations

import functools
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    data_table: str | None
    events_table: str | None
    data_bucket: str | None
    ssm_prefix: str
    stage: str
    site_url: str

    @property
    def is_aws(self) -> bool:
        return bool(self.data_table)


@functools.cache
def get_settings() -> Settings:
    return Settings(
        data_table=os.environ.get("DATA_TABLE"),
        events_table=os.environ.get("EVENTS_TABLE"),
        data_bucket=os.environ.get("DATA_BUCKET"),
        ssm_prefix=os.environ.get("SSM_PREFIX", "/recipeagent"),
        stage=os.environ.get("STAGE", "local"),
        site_url=os.environ.get("SITE_URL", "https://recipes.claytondavis.dev"),
    )
