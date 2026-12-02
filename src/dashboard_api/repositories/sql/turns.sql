-- One row per user question with its Cristal side, the Copilot tool timings and every step error.
-- {where} is built by repositories/traces.py from fixed fragments; values are bound as :parameters.
WITH turns AS (
  SELECT t.operation_id, t.conversation_id, t.user_name, t.user_email, t.channel, t.model,
         t.question, t.final_answer, t.turn_start, t.turn_duration_ms, t.success, t.tool_names,
         t.uses_databricks, t.copilot_tool_span_id, t.mlflow_trace_id, t.match_method,
         t.databricks_duration_ms, t.databricks_state, t.databricks_input_tokens, t.databricks_output_tokens,
         t.databricks_total_tokens, t.databricks_cost, t.databricks_llm_calls, t.databricks_tools_called,
         t.databricks_sql, t.databricks_tool_errors
  FROM {e2e_turns} t
  WHERE t.turn_type = 'user_turn' AND {where}
),
copilot_side AS (
  SELECT s.trace_id AS operation_id,
         max(CASE WHEN s.span_id = t.copilot_tool_span_id THEN s.duration_ms END) AS cristal_tool_ms,
         sum(CASE WHEN s.name = 'execute_tool' AND s.span_id <> coalesce(t.copilot_tool_span_id, '')
                  THEN s.duration_ms ELSE 0 END) AS other_tool_ms,
         count_if(s.name = 'execute_tool') AS copilot_tool_calls,
         concat_ws(' | ', collect_list(
           CASE WHEN upper(coalesce(s.status_code, '')) LIKE '%ERROR%'
                THEN left(coalesce(s.attributes:['error.message']::string, s.attributes:['exception.message']::string,
                                   s.attributes:['error.type']::string, s.result_code, 'Error'), 300) END)) AS copilot_errors
  FROM {copilot_otel_spans} s
  JOIN turns t ON s.trace_id = t.operation_id
  GROUP BY s.trace_id
),
cristal_side AS (
  SELECT t.operation_id,
         concat_ws(' | ', collect_list(
           CASE WHEN upper(coalesce(CAST(s.status.code AS STRING), '')) LIKE '%ERROR%'
                  OR s.attributes:['mlflow.spanOutputs']::string LIKE '%ERROR:%'
                THEN left(coalesce(nullif(s.status.message, ''),
                                   substr(s.attributes:['mlflow.spanOutputs']::string,
                                          instr(s.attributes:['mlflow.spanOutputs']::string, 'ERROR:'))), 300) END)) AS cristal_errors
  FROM {sql_agent_otel_spans} s
  JOIN turns t ON regexp_replace(s.trace_id, '^tr-', '') = regexp_replace(t.mlflow_trace_id, '^tr-', '')
  GROUP BY t.operation_id
)
SELECT t.*,
       c.cristal_tool_ms, c.other_tool_ms, c.copilot_tool_calls,
       concat_ws(' | ', nullif(c.copilot_errors, ''), nullif(d.cristal_errors, '')) AS error_text
FROM turns t
LEFT JOIN copilot_side c ON c.operation_id = t.operation_id
LEFT JOIN cristal_side d ON d.operation_id = t.operation_id
ORDER BY t.turn_start
