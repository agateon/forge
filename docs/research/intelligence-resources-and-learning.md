# 智能资源扩展与专业能力学习：研究札记

2026-12-12；延续本分支专业工程智能与 Runner 实证，不改变正式基线、版本或 Goal。

## 智能资源不是 Runner 的固有属性

0.6B 是 Agateon 被测模型，不是独立评价者。普通 CPU Runner 可以运行合法 Harness 调用外部强模型 API，不必加载权重；也可使用更大 CPU/GPU Runner、内网 GPU、自托管推理服务。4-bit 权重理论下限约 0.5 bytes/parameter，需额外考虑量化元数据、KV cache、运行时、上下文及吞吐，MoE 激活参数不能代替总权重估算。GitHub larger GPU runners 需相应组织计划并计费。[规格](https://docs.github.com/en/actions/reference/runners/larger-runners)；[价格](https://docs.github.com/en/billing/reference/actions-runner-pricing)。自托管优先复用 llama.cpp/vLLM/SGLang 等成熟服务；[vLLM 多 GPU/多机](https://docs.vllm.ai/en/stable/serving/parallelism_scaling/) 仅适合实际可信网络与资源，不自建分布式推理。

候选智能来源：现有用户订阅合法 Harness；[Groq](https://console.groq.com/docs/rate-limits) 开发者限额表目前列 GPT-OSS 120B 30 RPM/1000 RPD/8000 TPM/200000 TPD；[OpenRouter 免费模型](https://openrouter.ai/collections/free-models)；[Gemini API](https://ai.google.dev/gemini-api/docs/pricing) 部分模型免费额度；[HF Inference Providers](https://huggingface.co/docs/inference-providers/pricing)；有授权的商业推理及内网端点。实际账号、模型可用性、上下文、工具调用、隐私/保留策略、成本、许可须探测；免费不是稳定 SLA 或私有源码外传授权。GitHub Models 已于 2026-07-30 [退休](https://docs.github.com/en/github-models)，不作为新依赖。不得把 GITHUB_TOKEN 当模型授权，不搬运个人凭据，不自动开通付费服务。所有来源通过现有 Harness 原生配置，Forge 不建设模型市场、代理或认证系统。

## 专业能力优化的递进路径

1. 首先把有效反例、测试、决策及可复用专业方法沉淀为宿主工程资产；确定性可做的事不交给模型。
2. 对仍需智能的任务，利用实际候选/原始证据优化工作包、Skill、few-shot 和工具选择；可借鉴 DSPy 等评估驱动优化，但不建立通用提示词平台。
3. 有足够合法数据与明确重复瓶颈时，研究开放权重专业模型或验证器微调。先选已训练的候选，不默认自训。SWE-Gym 报告不到500条交互轨迹微调32B模型取得 SWE-bench Verified 约14个百分点增益（[研究](https://proceedings.mlr.press/v267/pan25g.html)、[项目](https://github.com/SWE-Gym/SWE-Gym)）；[OpenHands LM](https://huggingface.co/OpenHands/openhands-lm-32b-v0.1)、[SWE-RL](https://arxiv.org/abs/2502.18449) 提供专业训练线索。用 [Unsloth](https://unsloth.ai/docs/get-started/fine-tuning-llms-guide)、[TRL](https://huggingface.co/docs/trl/index) 复用 LoRA/QLoRA/SFT/DPO/RL，不自行训练基础模型。代码修复 benchmark 不证明架构、安全、产品体验评审能力。

Forge 历史事实可能成为训练材料，但不是天然标签。区分实际证据、独立裁决、失败反例及作者声明；保留输入/候选/环境/结果身份，清除秘密、私有数据和未经许可的模型输出，按项目/时间划分训练及留出评估防泄漏。默认项目数据不离开授权域，不自动训练、不自动上线新权重。优先专业窄任务（候选诊断、证据缺口识别、反例建议）；授权、CAS/Fencing、验收硬门禁永远由确定性机制承担。微调不等于提升通用推理，也不让弱模型自动成为合格独立专家。

## 研究优先级与实证

优先比较已有强模型 fresh context、合法低成本托管开放模型与已有本地模型在同一真实宿主反例任务中的实际发现质量、误报、证据、工具成功、成本与人工触碰；使用已知案例做机制回归，另用未见真实工作评价泛化，不要求大 benchmark 或多家订阅。没有授权 API/GPU 时保持已有强模型+Runner 路径。若专业模型确有长期重复收益且授权/数据/算力具备，才比较未微调基线、上下文优化与微调，在独立留出任务上证明增益及无实质回归；不得以训练损失、参数规模或单个成功案例裁决。Forge 自身可做协议/安装/可信事务研究，宿主可获得适用工程能力；通用改善与项目特有资产分别归属。无新增子系统、义务、路线图变更。

本轮官方资料调研与架构研究，未调用上述模型服务、购买计算、训练模型或实测其独立专业审查效果。额度是文档观察，非用户可用授权证明。
