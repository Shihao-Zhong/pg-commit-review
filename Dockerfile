# One image for every step: the builds, the model and the judge.
# The user inside has the id of the user outside, so both can use the files.
FROM ubuntu:24.04
ARG USER_ID=1001
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -qq -y --no-install-recommends \
      bison flex ccache gcc g++ make meson ninja-build pkg-config gdb strace locales tzdata \
      perl libipc-run-perl libicu-dev liblz4-dev libreadline-dev libssl-dev \
      libxml2-dev libzstd-dev zlib1g-dev \
      git python3 jq curl ca-certificates ripgrep patch file less xxd bc \
      procps psmisc lsof iproute2 netcat-openbsd openssl >/dev/null
# Other encodings and an unusual case mapping, so such bugs can show.
RUN locale-gen en_US.UTF-8 en_US tr_TR.UTF-8 ja_JP.EUC-JP ko_KR.EUC-KR >/dev/null
RUN mkdir -p /opt/claude && curl -fsSL https://claude.ai/install.sh | HOME=/opt/claude bash >/dev/null \
 && chmod -R a+rX /opt/claude && ln -s /opt/claude/.local/bin/claude /usr/local/bin/claude \
 && claude --version
RUN useradd --create-home --non-unique --uid "$USER_ID" --shell /bin/bash pg
USER pg
