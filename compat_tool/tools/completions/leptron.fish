# LEPTRON_COMPLETION=1
function __leptron_candidates
    set -l words (commandline -opc)
    set -e words[1]
    set -l current (commandline -ct | string unescape)
    command leptron __complete $words "$current" 2>/dev/null
end
complete -c leptron -f -a '(__leptron_candidates)'
