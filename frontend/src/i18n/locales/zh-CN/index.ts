import { common } from "./common";
import { workspace } from "./workspace";
import { chat } from "./chat";
import { settings } from "./settings";
import { mcp } from "./mcp";
import { skills } from "./skills";
import { preview } from "./preview";

export const zhCN = { ...common, ...workspace, ...chat, ...settings, ...mcp, ...skills, ...preview } as const;
