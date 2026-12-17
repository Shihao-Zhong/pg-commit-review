# Sourced by ./setup and ./review. Finds or asks for what the model runs on, and
# leaves it in $secret (the name) and $token (the value). Never prints the value.

valid_token() { [[ $1 =~ ^sk-ant-(oat|api)[0-9]{2}-[A-Za-z0-9_-]{60,}$ ]]; }

# Reads a pasted token without showing it. A terminal often breaks a long token
# over two lines, so whatever arrives within a second belongs to it.
read_token() {
  local line
  token=
  IFS= read -rs line || return 1
  token=$line
  while IFS= read -rs -t 1 line; do token+=$line; done
  token=$(printf %s "$token" | tr -d '[:space:]')
}

get_token() {
  token=${CLAUDE_CODE_OAUTH_TOKEN:-${ANTHROPIC_API_KEY:-}}
  if [ -n "$token" ]; then
    echo "Using the token that is already in your environment."
  else
    echo
    echo "The reviews run on your Claude plan, or on an API key."
    if command -v claude >/dev/null; then
      echo "For the plan, log in now. At the end you get a token to copy."
      read -rp "Press Enter to log in, or type k to use an API key: " answer
      if [ "$answer" = k ]; then
        echo "Get a key here: https://platform.claude.com/settings/keys"
      else
        claude setup-token
      fi
    else
      echo "For the plan, run \"claude setup-token\" where Claude Code is installed."
      echo "For an API key, go to https://platform.claude.com/settings/keys"
    fi
    # "read -s" alone shows what arrives between two reads.
    if [ -t 0 ]; then
      trap 'stty echo' EXIT
      stty -echo
    fi
    while :; do
      printf 'Paste the token here (it stays hidden), then press Enter: '
      read_token || { echo; echo "No token, so nothing was set up."; exit 1; }
      echo
      valid_token "$token" && break
      echo "That does not look complete. It starts with sk-ant- and is about 100 characters long."
    done
    if [ -t 0 ]; then
      stty echo
      trap - EXIT
    fi
  fi
  case $token in
    sk-ant-api*) secret=ANTHROPIC_API_KEY ;;
    *) secret=CLAUDE_CODE_OAUTH_TOKEN ;;
  esac
}
