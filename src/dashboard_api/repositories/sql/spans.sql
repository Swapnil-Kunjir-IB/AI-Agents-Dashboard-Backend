-- Every step of the selected questions, from Copilot (App Insights) and Cristal (MLflow).
-- Cristal root steps are placed under the Copilot step that called Cristal. Inputs/outputs are truncated.
-- {where} filters e2e_turns the same way as turns.sql.
WITH turns AS (
  SELECT t.operation_id, t.copilot_tool_span_id, t.mlflow_trace_id
  FROM {e2e_turns} t
  WHERE t.turn_type = 'user_turn' AND {where}
)
SELECT t.operation_id AS turn_id, 'copilot' AS source, s.span_id, nullif(s.parent_span_id, '') AS parent_span_id,
       s.trace_id, s.name, coalesce(s.attributes:['span_type']::string, s.name) AS span_type,
       coalesce(s.attributes:['gen_ai.tool.name']::string, '') AS tool_name,
       s.time AS start_time, s.duration_ms, s.status_code,
       left(coalesce(s.attributes:['error.message']::string, s.attributes:['exception.message']::string,
                     s.attributes:['error.type']::string, s.result_code), 1000) AS error,
       coalesce(s.attributes:['gen_ai.request.model']::string, s.attributes:['gen_ai.response.model']::string) AS model,
       CAST(s.attributes:['gen_ai.usage.input_tokens']::string AS DOUBLE) AS input_tokens,
       CAST(s.attributes:['gen_ai.usage.output_tokens']::string AS DOUBLE) AS output_tokens,
       left(coalesce(s.attributes:['gen_ai.input.messages']::string, s.attributes:['gen_ai.tool.call.arguments']::string), {content_chars}) AS input,
       left(coalesce(s.attributes:['gen_ai.output.messages']::string, s.attributes:['gen_ai.tool.call.result']::string), {content_chars}) AS output
FROM {copilot_otel_spans} s
JOIN turns t ON s.trace_id = t.operation_id
UNION ALL
SELECT t.operation_id, 'databricks', s.span_id, coalesce(nullif(s.parent_span_id, ''), t.copilot_tool_span_id),
       s.trace_id, s.name, s.attributes:['mlflow.spanType']::string, '',
       s.time, (s.end_time_unix_nano - s.start_time_unix_nano) / 1e6, CAST(s.status.code AS STRING),
       left(coalesce(nullif(s.status.message, ''),
                     CASE WHEN s.attributes:['mlflow.spanOutputs']::string LIKE '%ERROR:%'
                          THEN substr(s.attributes:['mlflow.spanOutputs']::string,
                                      instr(s.attributes:['mlflow.spanOutputs']::string, 'ERROR:')) END), 1000),
       s.attributes:['mlflow.llm.model']::string,
       CAST(get_json_object(s.attributes:['mlflow.chat.tokenUsage']::string, '$.input_tokens') AS DOUBLE),
       CAST(get_json_object(s.attributes:['mlflow.chat.tokenUsage']::string, '$.output_tokens') AS DOUBLE),
       left(s.attributes:['mlflow.spanInputs']::string, {content_chars}),
       left(s.attributes:['mlflow.spanOutputs']::string, {content_chars})
FROM {sql_agent_otel_spans} s
JOIN turns t ON regexp_replace(s.trace_id, '^tr-', '') = regexp_replace(t.mlflow_trace_id, '^tr-', '')
