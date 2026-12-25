"""
论文 Section IV-F-3 & Fig. 12 的行为克隆策略网络（5 层全连接 MLP）：
输入维度: 3 * No（原版）或 3 * No + 10（V2 增强状态摘要特征）
隐藏层维度: 512 -> 256 -> 128 -> 64 (ReLU；V2 可选 LayerNorm 加速收敛)
输出层维度: 6 (对应 6 个搜索算子 JBX, TPX, MPX, Swap, Reassign, Improve; 推理时经 Softmax 输出概率)
"""
from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

import numpy as np
import torch
import torch.nn as nn


class OperatorPolicyMLP(nn.Module):
    def __init__(
        self,
        input_dim: int,
        num_actions: int = 6,
        hidden_dims: Sequence[int] = (512, 256, 128, 64),
        dropout: float = 0.0,
        use_layernorm: bool = False,
    ) -> None:
        super().__init__()
        self.input_dim = input_dim
        self.num_actions = num_actions
        self.hidden_dims = list(hidden_dims)
        self.dropout_rate = float(dropout)
        self.use_layernorm = bool(use_layernorm)

        layers: List[nn.Module] = []
        in_d = input_dim
        for h_d in hidden_dims:
            layers.append(nn.Linear(in_d, h_d))
            if self.use_layernorm:
                layers.append(nn.LayerNorm(h_d))
            layers.append(nn.ReLU())
            if dropout > 0.0:
                layers.append(nn.Dropout(p=dropout))
            in_d = h_d
        layers.append(nn.Linear(in_d, num_actions))
        self.net = nn.Sequential(*layers)
        self._np_cache: Optional[List[Tuple]] = None

    def invalidate_np_cache(self) -> None:
        self._np_cache = None

    def _get_np_layers(self) -> List[Tuple]:
        if self._np_cache is None:
            cached: List[Tuple] = []
            for m in self.net:
                if isinstance(m, nn.Linear):
                    w = m.weight.detach().cpu().numpy().astype(np.float32, copy=True)
                    b = m.bias.detach().cpu().numpy().astype(np.float32, copy=True)
                    cached.append(("linear", w, b))
                elif isinstance(m, nn.LayerNorm):
                    gamma = m.weight.detach().cpu().numpy().astype(np.float32, copy=True)
                    beta = m.bias.detach().cpu().numpy().astype(np.float32, copy=True)
                    cached.append(("layernorm", gamma, beta, np.float32(m.eps)))
                elif isinstance(m, nn.ReLU):
                    cached.append(("relu",))
            self._np_cache = cached
        return self._np_cache

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """返回原始 logits（训练时直接送入 CrossEntropyLoss）。"""
        return self.net(x)

    @torch.no_grad()
    def predict_action_probs(self, state_vec: Sequence[float]) -> torch.Tensor:
        """推理时经 Softmax 输出 6 个算子的选择概率分布。"""
        probs = self.predict_batch_probs([state_vec])
        return torch.from_numpy(probs[0])

    def predict_batch_probs(self, state_matrix: Sequence[Sequence[float]]) -> np.ndarray:
        """纯 NumPy 矩阵前向推理（与 PyTorch 权重完全等价，消除 CPU 调度开销提速 100x+）。"""
        x = np.asarray(state_matrix, dtype=np.float32)
        if x.ndim == 1:
            x = x[None, :]
        for op in self._get_np_layers():
            kind = op[0]
            if kind == "linear":
                _, w, b = op
                x = x @ w.T + b
            elif kind == "layernorm":
                _, gamma, beta, eps = op
                mean = np.mean(x, axis=-1, keepdims=True)
                var = np.var(x, axis=-1, keepdims=True)
                x = (x - mean) / np.sqrt(var + eps) * gamma + beta
            elif kind == "relu":
                np.maximum(x, 0.0, out=x)
        x = x - np.max(x, axis=-1, keepdims=True)
        exp_x = np.exp(x)
        return exp_x / np.sum(exp_x, axis=-1, keepdims=True)
