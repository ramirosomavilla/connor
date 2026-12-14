// The few Node built-ins the worker uses (the plugin's tsconfig has no @types/node).
declare module 'node:fs' {
  export function existsSync(path: string): boolean
  export function mkdirSync(path: string, options?: { recursive?: boolean }): unknown
  export function mkdtempSync(prefix: string): string
  export function readdirSync(path: string): string[]
  export function readFileSync(path: string, encoding: 'utf8'): string
  export function renameSync(from: string, to: string): void
  export function rmSync(path: string, options?: { recursive?: boolean; force?: boolean }): void
  export function writeFileSync(path: string, data: string): void
}
declare module 'node:os' {
  export function homedir(): string
  export function tmpdir(): string
}
declare module 'node:path' {
  export function join(...parts: string[]): string
}
declare module 'node:child_process' {
  export function spawn(command: string, args: string[]): { pid?: number; kill(): boolean }
}
declare const process: {
  pid: number
  env: Record<string, string | undefined>
  kill(pid: number, signal?: number | string): boolean
}
