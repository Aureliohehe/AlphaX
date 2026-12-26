export interface ResearchSuggestion {
  id: string;
  title: string;
  description: string;
  prompt: string;
}

export const RESEARCH_SUGGESTIONS: ResearchSuggestion[] = [
  {
    id: 'discover',
    title: 'Discover new alpha factors',
    description: '挖掘低波动与量价因子候选',
    prompt: '从本地 S&P 500 数据中挖掘低波动与量价因子候选，检查训练期 Rank IC、ICIR 与覆盖率，并提交配对诊断。',
  },
  {
    id: 'robustness',
    title: 'Evaluate factor robustness',
    description: '1d / 5d 配对稳健性与换手',
    prompt: '比较低波动窗口 2 与窗口 5 的 1d/5d 配对诊断，关注 Rank IC、ICIR、换手率与样本覆盖。',
  },
  {
    id: 'compare',
    title: 'Compare historical experiments',
    description: '比较实验指标并审查风险',
    prompt: '比较最近的配对评估实验：哪些配置在 Rank IC、ICIR 与换手上更稳健？指出仍需验证的风险。',
  },
];
