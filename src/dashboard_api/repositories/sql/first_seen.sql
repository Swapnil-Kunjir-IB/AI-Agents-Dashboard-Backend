-- First question ever asked by each person (for "new users").
SELECT user_name, min(turn_start) AS first_seen
FROM {copilot_turns}
WHERE turn_type = 'user_turn'
GROUP BY user_name
