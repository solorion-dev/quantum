---
name: quantum-collab
version: 0.1.0
description: "Quantum collaboration board skill. Use to create, list, update or move collab goals, sub-goals, tasks and tags through quantum_collab_*, or to read a goal's kanban, activity or stats. Not the Tritium Tracker (TRK ids)."
tags: [quantum, fleet]
status: active
provenance: quantum
aliases: []
dependencies:
  tools: [quantum_collab_goal_create, quantum_collab_goal_list, quantum_collab_goal_get, quantum_collab_goal_update, quantum_collab_subgoal_create, quantum_collab_subgoal_update, quantum_collab_task_create, quantum_collab_task_list, quantum_collab_task_update, quantum_collab_task_move, quantum_collab_tag_create, quantum_collab_tag_list, quantum_collab_board, quantum_collab_activity, quantum_collab_stats]
  repos: [solorion-dev/hub-api]
  urls: []
maintainers: [quill]
---
# Quantum Collab

Child of `quantum`. It replaces the "no child skill yet" routing row TRK-0788 added (TRK-0854). Tool names, floors and behaviour were taken from hub-api `TOOL_DEFS` on `main` @ `6499bab` (2026-12-02). If the code changes, the code wins.

The collab board is the hub's goal → sub-goal → task tree. It is **not** the Tritium Tracker. Tracker items (`TRK-####`) use `quantum_tracker_*`. Don't file the same work in both places.

All 15 tools have a developer floor. Reads: `goal_list`, `goal_get`, `task_list`, `tag_list`, `board`, `activity`, `stats`. Writes: `goal_create`/`goal_update`, `subgoal_create`/`subgoal_update`, `task_create`/`task_update`/`task_move`, `tag_create`. There is no delete tool.

## Pass

1. Read first. Run `quantum_collab_goal_list` with `q`, or `quantum_collab_task_list`, so you don't create a duplicate.
2. Create in order: goal, then sub-goal (needs the goal id), then task (needs the sub-goal id). Put the owner/assignee and tags on the record itself.
3. To change status, use `quantum_collab_task_move` (sub-goal and/or status). Use `task_update` for title, assignee, tags, due date and notes.
4. For a status read-out, use `quantum_collab_board` (tasks by status for one goal) or `quantum_collab_stats`. Don't rebuild it from lists.
5. Writes are audited by the hub. Quote the ids you got back.

## Close

Write a `transient` or `project` memory with your own agent id when something changed (ids, paths, job ids). No secrets, tokens or personal details.
