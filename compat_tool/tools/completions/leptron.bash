# LEPTRON_COMPLETION=1
_leptron_complete() {
    local item i
    local -a request=()
    for ((i=1; i<=COMP_CWORD; i++)); do
        if [[ ${COMP_WORDS[i]} == = && ${COMP_WORDS[i-1]} == --* ]]; then
            ((i==COMP_CWORD)) && request+=("")
            continue
        fi
        request+=("${COMP_WORDS[i]}")
    done
    COMPREPLY=()
    while IFS= read -r item; do COMPREPLY+=("$item"); done < <(command leptron __complete --shell=bash "${request[@]}" 2>/dev/null)
    compopt -o filenames 2>/dev/null || :
}
complete -F _leptron_complete leptron
