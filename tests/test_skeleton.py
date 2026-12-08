import importlib

import pytest

MODULES = ["client", "errors", "offers", "instances", "cleanup", "bids"]


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name):
    assert importlib.import_module(f"vast_integrator.{name}"), f"vast_integrator.{name} imports"


def test_defaults_match_outline():
    from vast_integrator.offers import HostFilters

    f = HostFilters()
    assert (f.min_reliability, f.min_direct_ports, f.min_inet_down_mbps, f.min_cuda) == (0.98, 1, 500, 12.8), (
        "HostFilters defaults match OUTLINE.md section 2"
    )
