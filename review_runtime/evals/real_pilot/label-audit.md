# 标签审计

- dataset: `review_runtime\evals\real_pilot\dataset.yaml`
- dataset sha256: `a8182d9fd9de0832e9263b8c7f9fbf1541ebdfc2c4298e7f618f344e391c07bd`
- cases: 1
- labels: 7
- errors: 0
- warnings: 1

## Warnings

- playground-cart-coupon: tests/test_cart.py:13-18 跨度 6 行，其中只有 3 行是新增行；考虑拆细标签

