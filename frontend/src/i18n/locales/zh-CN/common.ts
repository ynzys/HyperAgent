import type { MessageCatalog } from "../../types";

export const common = {
  "common.loading": "正在加载...",
  "common.saving": "正在保存...",
  "common.save": "保存",
  "common.cancel": "取消",
  "common.close": "关闭",
  "common.remove": "移除",
  "common.delete": "删除",
  "common.refresh": "刷新",
  "common.copy": "复制",
  "common.copied": "已复制",
  "common.show": "显示",
  "common.hide": "隐藏",
  "common.enabled": "已启用",
  "common.disabled": "已禁用",
  "common.none": "无",
  "common.unavailable": "不可用",
  "common.error": "错误",
  "common.back": "返回",
} as const satisfies MessageCatalog;
