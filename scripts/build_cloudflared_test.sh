#!/usr/bin/env bash
set -euo pipefail

readonly SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
readonly BUILD_SCRIPT="${SCRIPT_DIR}/build_cloudflared.sh"
if [[ -x /ucrt64/bin/python.exe ]]; then
  readonly REAL_PYTHON=/ucrt64/bin/python.exe
else
  readonly REAL_PYTHON="$(command -v python3)"
fi
readonly TEMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/build-cloudflared-test.XXXXXX")"
trap 'rm -rf -- "${TEMP_ROOT}"' EXIT

die() {
  echo "build_cloudflared_test.sh: $*" >&2
  exit 1
}

mkdir -p "${TEMP_ROOT}/bin"
cat >"${TEMP_ROOT}/bin/python3" <<'PYTHON_WRAPPER'
#!/usr/bin/env bash
set -uo pipefail
tmp="$(mktemp)"
"${FIXTURE_REAL_PYTHON}" "$@" >"${tmp}"
python_rc=$?
if [[ "${FIXTURE_NEWLINE}" == "crlf" ]]; then
  tr -d '\r' <"${tmp}" | awk '{ printf "%s\r\n", $0 }'
else
  tr -d '\r' <"${tmp}"
fi
convert_rc=$?
rm -f -- "${tmp}"
if [[ ${python_rc} -ne 0 ]]; then
  exit "${python_rc}"
fi
exit "${convert_rc}"
PYTHON_WRAPPER
cat >"${TEMP_ROOT}/bin/go" <<'FAKE_GO'
#!/usr/bin/env bash
set -euo pipefail
: >"${FIXTURE_GO_CALL_MARKER}"
if [[ "${1:-}" == mod && "${2:-}" == download ]]; then
  cat "${FIXTURE_MODULE_JSON}"
  exit 0
fi
if [[ "${1:-}" == build ]]; then
  output=""
  while (($#)); do
    if [[ "$1" == -o ]]; then
      output="${2:-}"
      shift 2
    else
      shift
    fi
  done
  [[ -n "${output}" ]] || exit 91
  printf 'synthetic cloudflared build output\n' >"${output}"
  exit 0
fi
echo "unexpected fake go invocation" >&2
exit 92
FAKE_GO
chmod 700 "${TEMP_ROOT}/bin/python3" "${TEMP_ROOT}/bin/go"

to_python_path() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$1"
  else
    printf '%s\n' "$1"
  fi
}

write_module_json() {
  local output="$1"
  local module_dir="$2"
  local mutation="$3"
  local manifest_arg
  local module_dir_arg
  manifest_arg="$(to_python_path "${PROJECT_DIR}/pkg/cloudflared/manifest.json")"
  module_dir_arg="$(to_python_path "${module_dir}")"
  "${REAL_PYTHON}" - "${manifest_arg}" "${module_dir_arg}" "${mutation}" >"${output}" <<'PY'
import json
import sys
with open(sys.argv[1], encoding="utf-8") as f:
    pin = json.load(f)
module = {
    "Path": pin["module_path"],
    "Version": pin["module_version"],
    "Dir": sys.argv[2],
    "Sum": pin["module_sum"],
    "GoModSum": pin["go_mod_sum"],
}
mutation = sys.argv[3]
if mutation == "wrong-version":
    module["Version"] = "v0.0.0-wrong"
elif mutation == "wrong-module-sum":
    module["Sum"] = "h1:wrong-module-sum"
elif mutation == "wrong-go-mod-sum":
    module["GoModSum"] = "h1:wrong-go-mod-sum"
json.dump(module, sys.stdout)
PY
}

run_case() {
  local name="$1"
  local newline="$2"
  local mutation="$3"
  local proxy="$4"
  local expected="$5"
  local case_dir="${TEMP_ROOT}/${name}"
  local marker="${case_dir}/go-called"
  local rc=0
  mkdir -p "${case_dir}/module"
  write_module_json "${case_dir}/module.json" "${case_dir}/module" "${mutation}"
  env \
    PATH="${TEMP_ROOT}/bin:${PATH}" \
    FIXTURE_REAL_PYTHON="${REAL_PYTHON}" \
    FIXTURE_NEWLINE="${newline}" \
    FIXTURE_MODULE_JSON="${case_dir}/module.json" \
    FIXTURE_GO_CALL_MARKER="${marker}" \
    GOPROXY="${proxy}" \
    GOSUMDB=sum.golang.org \
    "${BUILD_SCRIPT}" \
      --goos windows --goarch amd64 --output "${case_dir}/cloudflared.exe" \
      >"${case_dir}/stdout" 2>"${case_dir}/stderr" || rc=$?

  if [[ "${expected}" == "success" ]]; then
    [[ ${rc} -eq 0 ]] || die "${name}: expected success, exit=${rc}: $(cat "${case_dir}/stderr")"
    [[ -f "${case_dir}/cloudflared.exe" ]] || die "${name}: missing fake build output"
    grep -Fq 'synthetic cloudflared build output' "${case_dir}/cloudflared.exe" ||
      die "${name}: unexpected fake build output"
    [[ -f "${marker}" ]] || die "${name}: Go fixture was not called"
  else
    [[ ${rc} -ne 0 ]] || die "${name}: expected failure"
    grep -Fq "${expected}" "${case_dir}/stderr" ||
      die "${name}: expected error '${expected}': $(cat "${case_dir}/stderr")"
    [[ ! -e "${case_dir}/cloudflared.exe" ]] || die "${name}: invalid metadata reached build output"
    if [[ "${expected}" == *"must not use"* ]]; then
      [[ ! -f "${marker}" ]] || die "${name}: invalid proxy reached Go"
    fi
  fi
  printf 'PASS %s exit=%s\n' "${name}" "${rc}"
}

run_case "lf-valid" lf valid https://proxy.golang.org success
run_case "crlf-valid" crlf valid https://proxy.golang.org success
run_case "wrong-version" crlf wrong-version https://proxy.golang.org "Go module version mismatch"
run_case "wrong-module-sum" crlf wrong-module-sum https://proxy.golang.org "Go module checksum mismatch"
run_case "wrong-go-mod-sum" crlf wrong-go-mod-sum https://proxy.golang.org "Go module go.mod checksum mismatch"
run_case "direct-fallback-rejected" crlf valid https://proxy.golang.org,direct "must not use direct"
run_case "off-proxy-rejected" crlf valid off "must not use off"
