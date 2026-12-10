// Meltingplot fork: regression test for the Monaco setup, which upstream 6f279e21 ("Added Ctrl+Click navigation
// to the G-code editor") made call registerDuetLinkHandler, an export no published @duet3d/monacotokens has
// (3.7.1 lacks it). Calling it unchecked rejected the setup that every editor awaits
import { afterEach, describe, expect, it, vi } from "vitest";

// ensureMonaco() loads these before it touches the tokens package (src/utils/monaco.ts:22-30). The worker and
// the editor contributions need a browser, the router and the plugin loader need the virtual modules of vite.config.mts
const monaco = vi.hoisted(() => ({ stub: "monaco" }));
vi.mock("@/utils/monaco-worker?worker", () => ({ default: class {} }));
vi.mock("@/utils/monaco-init", () => ({ monaco }));
vi.mock("@/router", () => ({ default: { push: vi.fn() } }));
vi.mock("@/plugins", () => ({ isPluginLoaded: vi.fn(() => true) }));

// The setup runs once per module instance (src/utils/monaco.ts:16), so each case loads a fresh one
async function loadEnsureMonaco(tokens: Record<string, unknown>) {
	vi.resetModules();
	vi.doMock("@duet3d/monacotokens", () => tokens);
	return (await import("@/utils/monaco")).ensureMonaco;
}

describe("ensureMonaco", () => {
	afterEach(() => {
		vi.doUnmock("@duet3d/monacotokens");
	});

	it("loads Monaco when the tokens package has no registerDuetLinkHandler", async () => {
		const registerDuetLanguages = vi.fn();
		// A module namespace reads a missing export as undefined. The vitest mock throws on a key its factory
		// does not return, so the key is there with the value the real package gives
		const ensureMonaco = await loadEnsureMonaco({ registerDuetLanguages, registerDuetLinkHandler: undefined });

		await expect(ensureMonaco()).resolves.toBe(monaco);
		expect(registerDuetLanguages).toHaveBeenCalledWith(monaco);
	});

	it("registers the link handler when the tokens package has registerDuetLinkHandler", async () => {
		const registerDuetLinkHandler = vi.fn();
		const ensureMonaco = await loadEnsureMonaco({ registerDuetLanguages: vi.fn(), registerDuetLinkHandler });

		await expect(ensureMonaco()).resolves.toBe(monaco);
		expect(registerDuetLinkHandler).toHaveBeenCalledWith(monaco, {
			openFile: expect.any(Function),
			openObjectModelPath: expect.any(Function),
			canOpenObjectModelPath: expect.any(Function)
		});
	});

	// Fails once an update of @duet3d/monacotokens brings registerDuetLinkHandler: then drop the guard in
	// src/utils/monaco.ts:32-37 for upstream's plain call, and this case with it
	it("runs against a tokens package without registerDuetLinkHandler", async () => {
		const tokens = await vi.importActual<Record<string, unknown>>("@duet3d/monacotokens");

		expect(tokens.registerDuetLinkHandler).toBeUndefined();
	});
});
