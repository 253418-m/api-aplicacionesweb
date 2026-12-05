"""Resume los máximos observados por contenedor durante el ensayo."""

from collections import defaultdict
from pathlib import Path
import re
import sys


def mib(value):
    amount, unit = re.fullmatch(r"([\d.]+)([A-Za-z]+)", value.strip()).groups()
    return float(amount) * {"B": 1 / 1048576, "kB": 1000 / 1048576, "MB": 1e6 / 1048576,
                            "GB": 1e9 / 1048576, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024}[unit]


rows = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
samples = []
for line in Path(sys.argv[1]).read_text().splitlines():
    if line == "sample":
        samples.append({})
        continue
    name, cpu, ram, disk = line.split("|")
    read, written = disk.split("/")
    values = float(cpu.rstrip("%")), mib(ram.split("/")[0]), mib(read), mib(written)
    samples[-1][name] = values[1]
    rows[name] = [max(old, sample) for old, sample in zip(rows[name], values, strict=True)]
if not rows:
    raise SystemExit("El ensayo no produjo métricas de contenedores.")
print(f"Pico agregado simultáneo muestreado: {max(sum(sample.values()) for sample in samples):.1f} MiB.")
print("| Contenedor | CPU máxima % | RAM máxima MiB | Lectura MiB | Escritura MiB |")
print("| --- | ---: | ---: | ---: | ---: |")
for name, values in sorted(rows.items()):
    print("| " + name + " | " + " | ".join(f"{value:.1f}" for value in values) + " |")
