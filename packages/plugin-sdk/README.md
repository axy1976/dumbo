# Dumbo Plugin SDK

Write action plugins that let Dumbo do things on your behalf — calendar,
email, filesystem, security, TV, lights, locks, GitHub, Notion, Slack, and more.

## Plugin Interface

```typescript
interface DumboPlugin {
  name: string;
  description: string;
  parameters: JsonSchema;        // JSON Schema for input validation
  riskLevel: "low" | "medium" | "high" | "critical";
  execute: (params: any) => Promise<ActionResult>;
}

interface ActionResult {
  success: boolean;
  output?: any;
  error?: string;
}
```

## Built-in Plugins

| Plugin | Actions | Risk |
|--------|---------|------|
| `calendar` | create_event, list_events | medium |
| `email` | send_email, read_email | medium |
| `filesystem` | read_file, write_file, delete_file | medium/high |
| `security` | arm, disarm, lock_door, check_camera | critical/high |
| `tv` | turn_on, turn_off, set_volume, set_input | medium |
| `lights` | turn_on, turn_off, set_brightness | medium |
| `locks` | lock, unlock, status | high |

## Creating a Plugin

1. Create a new directory: `packages/plugin-sdk/plugins/my-plugin/`
2. Implement `DumboPlugin` interface
3. Register in `packages/plugin-sdk/index.ts`
4. The plugin loads at runtime in both Tauri and Flutter apps

## Example: GitHub Plugin

```typescript
import { DumboPlugin, ActionResult } from "@dumbo/plugin-sdk";

const githubPlugin: DumboPlugin = {
  name: "github",
  description: "Create issues, list PRs, comment on issues",
  parameters: {
    type: "object",
    properties: {
      action: { type: "string", enum: ["create_issue", "list_prs"] },
      repo: { type: "string" },
      title: { type: "string" },
      body: { type: "string" },
    },
    required: ["action", "repo"],
  },
  riskLevel: "medium",
  execute: async (params) => {
    const res = await fetch(`https://api.github.com/repos/${params.repo}/issues`, {
      method: "POST",
      headers: { Authorization: `token ${process.env.GITHUB_TOKEN}` },
      body: JSON.stringify({ title: params.title, body: params.body }),
    });
    return { success: res.ok, output: await res.json() };
  },
};

export default githubPlugin;
```
