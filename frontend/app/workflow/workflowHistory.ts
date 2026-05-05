/** POST /workflow/run 入库快照（ChatGPT 式对话历史的一条）；SSE 不得写入。 */
export type WorkflowHistoryItem = {
  id: string;
  prompt: string;
  topic: string;
  result: any;
  evaluation: any;
  timestamp: number;
  indexInTopic: number;
};
