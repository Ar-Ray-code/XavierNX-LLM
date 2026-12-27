# Sourced by both entry points. ENV_FILE may also point to qwen-nx/.env.
env_file=${ENV_FILE:-$v/.env}
if [[ -f "$env_file" ]]; then
  # shellcheck source=/dev/null
  source "$env_file"
fi
if [[ -z ${VAL_NODES:-} ]]; then
  hosts=()
  for n in ${WORKER_NODES:-} "${HOST_NODE:?configure .env or set VAL_NODES}"; do
    [[ $n == *@* ]] || n="${NODE_USER:?set NODE_USER}@$n"
    hosts+=("$n")
  done
  VAL_NODES="${hosts[*]}"
fi
export VAL_NODES VAL_URL VAL_MODEL
