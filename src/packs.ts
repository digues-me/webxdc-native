import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

let cachedAskXdc: Buffer | null = null;
let cachedPresenceXdc: Buffer | null = null;
let cachedBotConfigXdc: Buffer | null = null;
let cachedAssistantTaskXdc: Buffer | null = null;
let cachedScreenXdc: Buffer | null = null;

function readPack(filename: string): Buffer {
  // Compiled output lives at dist-ts/packs.js -> ../packs/<filename>
  const packPath = fileURLToPath(new URL(`../packs/${filename}`, import.meta.url));
  return readFileSync(packPath);
}

export function getAskXdcBuffer(): Buffer {
  if (!cachedAskXdc) cachedAskXdc = readPack("ask-v1.ask.xdc");
  return cachedAskXdc;
}

export function getPresenceXdcBuffer(): Buffer {
  if (!cachedPresenceXdc) cachedPresenceXdc = readPack("presence-v1.presence.xdc");
  return cachedPresenceXdc;
}

export function getBotConfigXdcBuffer(): Buffer {
  if (!cachedBotConfigXdc) cachedBotConfigXdc = readPack("bot-config-v1.config.xdc");
  return cachedBotConfigXdc;
}

export function getAssistantTaskXdcBuffer(): Buffer {
  if (!cachedAssistantTaskXdc) cachedAssistantTaskXdc = readPack("assistant-task-v1.task.xdc");
  return cachedAssistantTaskXdc;
}

export function getScreenXdcBuffer(): Buffer {
  if (!cachedScreenXdc) cachedScreenXdc = readPack("screen-v1.screen.xdc");
  return cachedScreenXdc;
}
