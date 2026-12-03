# Package gate. Exits non-zero if any stage fails, so the exit code is the verdict.
#
# No third-party packages (see requirements.txt): the whole pipeline is standard
# library, so this image needs no network at build time beyond the base layer.
FROM python:3.11-slim

WORKDIR /w
COPY . /w

# inventory -> resource budget -> syntax -> 42-check regression -> demo case
# twice with a pinned clock (graphs must be byte-identical).
CMD ["python3", "src/reproduce.py"]
