FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS base

# Freeze the Debian repository as well as the base and Python wheel inputs.
RUN rm /etc/apt/sources.list.d/debian.sources \
 && echo 'deb [check-valid-until=no] https://snapshot.debian.org/archive/debian/20261124T000000Z/ bookworm main' > /etc/apt/sources.list \
 && apt-get -o Acquire::Retries=3 update \
 && apt-get install -y --no-install-recommends coreutils=9.1-1 sqlite3=3.40.1-2+deb12u2 strace=6.1-0.1 \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.lock /opt/requirements.lock
RUN python -m pip download --no-cache-dir --require-hashes --only-binary=:all: \
        -r /opt/requirements.lock -d /opt/wheels \
 && python -m pip install --no-cache-dir --no-compile --no-index --require-hashes \
        --find-links=/opt/wheels -r /opt/requirements.lock \
 && python -m pip check \
 && python -c "from importlib.metadata import version; assert version('verifiers') == '0.4.1'"

ENV PIP_NO_INDEX=1 PIP_FIND_LINKS=/opt/wheels PIP_ONLY_BINARY=:all: \
    PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /work
USER nobody:nogroup

FROM base AS single-turn
COPY agent_runner.py /opt/rl/agent_runner.py

FROM single-turn AS session
COPY session_runner.py /opt/rl/session_runner.py

FROM single-turn AS sandbox
