# Sourced by the experiment scripts. Two arms with memory, the way most people use Claude Code:
#   plainmem: Claude Code alone, with its own auto memory on
#   pmem:     Claude Code with prodproxy, with auto memory and prodproxy's project memory on
# Each starts from the same frozen seed every time (SEED_DIR/<arm>/automem and, for pmem, SEED_DIR/<arm>/knowledge),
# or from nothing when SEED_DIR is unset. The seed is copied into the trial, never used in place, so a run can't change
# what the next run starts from. A copy of exactly what the arm started with goes to <arm>/memory-start, and the queue
# runner checks its hash against the seed's before it counts the run. The user's own ~/.claude memory is never touched:
# auto memory lives in the trial folder (autoMemoryDirectory).

is_mem_arm() { [ "$1" = plainmem ] || [ "$1" = pmem ]; }

mem_settings() {  # $1 = trial folder
  printf '{"autoMemoryEnabled": true, "autoMemoryDirectory": "%s", "permissions": {"blockReadsOutsideWorkingDirectories": true}}' "$1/.automem"
}

mem_setup() {  # $1 = arm, $2 = trial folder, $3 = arm's output folder
  local arm="$1" T="$2" OUT="$3"
  rm -rf "$T/.automem" "$T/.knowledge" "$OUT/memory-start"
  mkdir -p "$T/.automem" "$OUT/memory-start/automem"
  [ "$arm" = pmem ] && mkdir -p "$T/.knowledge" "$OUT/memory-start/knowledge"
  if [ -n "${SEED_DIR:-}" ]; then
    [ -d "$SEED_DIR/$arm" ] || fail "the seed $SEED_DIR has no $arm folder"
    [ -d "$SEED_DIR/$arm/automem" ] && cp -R "$SEED_DIR/$arm/automem/." "$T/.automem/"
    if [ "$arm" = pmem ] && [ -d "$SEED_DIR/$arm/knowledge" ]; then cp -R "$SEED_DIR/$arm/knowledge/." "$T/.knowledge/"; fi
  fi
  chmod -R u+w "$T/.automem" "$T/.knowledge" 2>/dev/null || true
  cp -R "$T/.automem/." "$OUT/memory-start/automem/"
  if [ "$arm" = pmem ]; then cp -R "$T/.knowledge/." "$OUT/memory-start/knowledge/"; fi
  log "$arm: memory from ${SEED_DIR:-nothing (first task on this project)}: $(find "$T/.automem" -type f | wc -l | tr -d ' ') auto-memory file(s)$([ "$arm" = pmem ] && printf ', %s prodproxy memory file(s)' "$(find "$T/.knowledge" -type f | wc -l | tr -d ' ')")"
}

mem_collect() {  # $1 = arm, $2 = trial folder, $3 = arm's output folder: what the arm's memory holds at the end
  local arm="$1" T="$2" OUT="$3"
  rm -rf "$OUT/automem"; cp -R "$T/.automem" "$OUT/automem"
  if [ "$arm" = pmem ]; then rm -rf "$OUT/knowledge"; cp -R "$T/.knowledge" "$OUT/knowledge"; fi
  log "$arm: memory at the end: $(find "$OUT/automem" -type f | wc -l | tr -d ' ') auto-memory file(s)$([ "$arm" = pmem ] && printf ', %s prodproxy memory file(s)' "$(find "$OUT/knowledge" -type f | wc -l | tr -d ' ')")"
}
