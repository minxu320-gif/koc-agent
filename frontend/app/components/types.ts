export type Topic = {
  title: string;
  reason: string;
  hook: string;
  content_angle?: string;
  distribution_tip?: string;
  audience_fit?: string;
  risk_tip?: string;
  publish_time?: string;
};

export type ContentResult = {
  title: string;
  script: string;
  tags: string[];
};

export type ProfileAnalysis = {
  core_audience: string;
  primary_pain_points: string[];
  content_tone: string;
  growth_goal: string;
};

export type GrowthStrategy = {
  name: string;
  action: string;
  metric: string;
};

export type AnalysisResult = {
  analysis: string[];
  suggestions: string[];
};

export type ThinkingPhase =
  | "分析用户画像..."
  | "匹配热点趋势..."
  | "计算爆款概率..."
  | "生成增长路径...";
