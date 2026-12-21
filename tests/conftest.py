import os

from hypothesis import HealthCheck, settings

# HYPOTHESIS_PROFILE=deep runs the fuzz and property tests with many more examples (used before a release).
settings.register_profile("deep", max_examples=3000, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))
