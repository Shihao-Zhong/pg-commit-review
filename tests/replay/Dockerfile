# The image with a "claude" that plays back an earlier run, for tests/flow.sh.
FROM pcr
COPY --chmod=755 claude /usr/local/bin/replay
COPY runs /replay
USER root
RUN ln -sf /usr/local/bin/replay /usr/local/bin/claude
USER pg
