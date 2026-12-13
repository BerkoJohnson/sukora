import os

os.environ["TENANCY_ENABLED"] = "false"

from .development import *


DATABASES["default"].setdefault("TEST", {})["NAME"] = "test_schoolsystem_core"

# Fixtures across the exeat, gate and reporting suites schedule departures
# relative to ``timezone.now()``; with the production 05:00-18:00 window active
# they would pass or fail depending on the runner's UTC hour. The window itself
# is covered deliberately, with its own pinned 05:00-18:00 settings, by
# ``core.test_exeat_night_window``.
EXEAT_ALLOWED_START_HOUR = 0
EXEAT_ALLOWED_END_HOUR = 24
