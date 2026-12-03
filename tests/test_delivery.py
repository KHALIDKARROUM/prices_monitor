from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]

def test_readme_paths_and_vendored_chart_integrity():
    spec = spec_from_file_location('delivery', ROOT / 'scripts/check_delivery.py')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    module.check_source()

def test_every_chart_has_a_named_accessible_text_summary():
    template = (ROOT / 'src/price_monitor/templates/index.html').read_text(encoding='utf-8')
    canvases = re.findall(r'<canvas\b([^>]+)>', template)
    assert len(canvases) == 4
    for attributes in canvases:
        assert 'role="img"' in attributes and 'aria-label=' in attributes
        description = re.search(r'aria-describedby="([^"]+)"', attributes)
        assert description
        for identifier in description[1].split():
            assert f'id="{identifier}"' in template


def test_compose_passes_every_documented_optional_setting_to_the_application():
    compose = (ROOT / 'docker-compose.yml').read_text(encoding='utf-8')
    app_service = compose.split('\n  mysql:\n')[0]
    passed = set(re.findall(r'^      ([A-Z][A-Z0-9_]+):', app_service, re.MULTILINE))
    example = (ROOT / '.env.example').read_text(encoding='utf-8')
    documented = set(re.findall(r'^(?:# )?([A-Z][A-Z0-9_]+)=', example, re.MULTILINE))
    # Local-only choices, or paths and credentials the compose file fixes itself.
    local_only = {'PRICE_MONITOR_API_KEY', 'PRICE_MONITOR_DEMO', 'PRICE_MONITOR_RATE_LIMIT_ENABLED',
                  'PRICE_MONITOR_DATA', 'PRICE_MONITOR_DB', 'PRICE_MONITOR_BITUMEN_DATA', 'MYSQL_CHARSET'}

    assert documented - local_only <= passed, sorted(documented - local_only - passed)
