-- When the same kind of question (Cristal or not) next worked after a time: the end of a disruption.
SELECT min(turn_start) AS next_success
FROM {e2e_turns}
WHERE turn_type = 'user_turn' AND success AND coalesce(uses_databricks, false) = :uses_cristal
  AND turn_start > :after
  AND (NOT :uses_cristal OR upper(coalesce(databricks_state, 'OK')) <> 'ERROR')
