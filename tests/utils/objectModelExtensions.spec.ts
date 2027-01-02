// Meltingplot fork: heat.mainsFrequency of our DSF must reach the model, see src/utils/objectModelExtensions.ts
import ObjectModel, { Heat } from "@duet3d/objectmodel";
import { afterEach, describe, expect, it } from "vitest";
import { nextTick, reactive, watch } from "vue";

import { formatModelValue } from "@/utils/objectModelExtensions";

const heatOf = (model: unknown) => (model as { heat: Record<string, unknown> }).heat;

describe("heat.mainsFrequency", () => {
	let stop: (() => void) | null = null;
	afterEach(() => { stop?.(); stop = null; });

	it("is listed with its value as soon as DSF sends it", () => {
		const model = new ObjectModel();
		expect(Object.keys(model.heat)).not.toContain("mainsFrequency");
		model.update({ heat: { mainsFrequency: 49.98 } });
		expect(heatOf(model).mainsFrequency).toBe(49.98);
		expect(Object.keys(model.heat)).toContain("mainsFrequency");
	});

	it("is listed as null while RRF does not follow the mains", () => {
		const model = new ObjectModel();
		model.update({ heat: { mainsFrequency: null } });
		expect(Object.keys(model.heat)).toContain("mainsFrequency");
		expect(heatOf(model).mainsFrequency).toBeNull();
		model.update({ heat: { mainsFrequency: 50.01 } });
		model.update({ heat: { mainsFrequency: null } });
		expect(heatOf(model).mainsFrequency).toBeNull();
	});

	it("triggers watchers of a reactive model, also with the first value", async () => {
		const model = reactive(new ObjectModel());
		const seen: Array<unknown> = [];
		stop = watch(() => heatOf(model).mainsFrequency, (value) => seen.push(value));
		for (const value of [49.98, 50.02, null]) {
			model.update({ heat: { mainsFrequency: value } });
			await nextTick();
		}
		expect(seen).toEqual([49.98, 50.02, null]);
	});

	it("is still missing in the package, else the extension can go", () => {
		expect(Object.keys(new Heat())).not.toContain("mainsFrequency");
	});

	it("is shown with two decimals, other values are not changed", () => {
		expect([50, 49.9, 49.98].map(value => formatModelValue("mainsFrequency", value))).toEqual(["50.00", "49.90", "49.98"]);
		expect(formatModelValue("coldExtrudeTemperature", 160)).toBe("160");
		expect(formatModelValue(0, 1.5)).toBe("1.5");
	});
});
