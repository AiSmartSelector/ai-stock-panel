"""Child process. Only receives a verified package and public chart inputs."""
import importlib.util
import json
import subprocess
import sys

import pandas as pd

# Run the packaged chart worker with in-memory, authenticated JS resources.
NODE = """
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const programs = input.programs;
delete input.programs;
const overlays = {exports:{}};
new Function('module', programs['main-chart-indicators.js'])(overlays);
const modules = {
  './main-chart-indicators': overlays.exports,
  fs: {readFileSync: key => key === 0 ? JSON.stringify(input) : programs[key]},
  path: {join: (_, name) => name},
  vm: require('vm')
};
new Function('require', '__dirname', programs['chart-worker.js'])(key => modules[key.replace(/^node:/, '')], '');
"""


def main():
    spec = importlib.util.spec_from_file_location("panel_core", sys.argv[1])
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    data = json.load(sys.stdin.buffer)
    bars, summary = data["bars"], data["summary"]
    series = core.calculate_cloud_indicators(bars, latest_only=summary)
    data["tracking"] = None if summary else core.calculate_tracking(bars, data["code"], data["name"])
    result = subprocess.run(["node", "-e", NODE], input=json.dumps(data, allow_nan=False).encode(),
                            stdout=subprocess.PIPE, timeout=15, check=True)
    charts = json.loads(result.stdout)
    if summary:
        point = series[-1]
        charts.update(swing=point["swing"], valuation=point["valuation"],
                      main_buy=[label for n, label in enumerate(("一买", "二买", "三买"), 1)
                                if point[f"buy{n}"]])
        return charts
    history = pd.DataFrame(bars).rename(columns={"time": "date"})
    return dict(charts=charts, cloud_indicators=series, purple=core.calculate_purple(history))


if __name__ == "__main__":
    print(json.dumps(main(), allow_nan=False))
