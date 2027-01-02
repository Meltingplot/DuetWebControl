// Meltingplot fork: heat.mainsFrequency and heat.mainsOffset of our DSF must reach the model, see src/utils/objectModelExtensions.ts
import ObjectModel, { Heat } from "@duet3d/objectmodel";
import { afterEach, describe, expect, it } from "vitest";
import { nextTick, reactive, watch } from "vue";

import { formatModelValue } from "@/utils/objectModelExtensions";

const heatOf = (model: unknown) => (model as { heat: Record<string, unknown> }).heat;

describe.each([
	{ key: "mainsFrequency", first: 49.98, second: 50.01 },
	{ key: "mainsOffset", first: 0.41, second: -0.07 }
])("heat.$key", ({ key, first, second }) => {
	let stop: (() => void) | null = null;
	afterEach(() => { stop?.(); stop = null; });

	it("is listed with its value as soon as DSF sends it", () => {
		const model = new ObjectModel();
		expect(Object.keys(model.heat)).not.toContain(key);
		model.update({ heat: { [key]: first } });
		expect(heatOf(model)[key]).toBe(first);
		expect(Object.keys(model.heat)).toContain(key);
	});

	it("is listed as null while RRF does not follow the mains", () => {
		const model = new ObjectModel();
		model.update({ heat: { [key]: null } });
		expect(Object.keys(model.heat)).toContain(key);
		expect(heatOf(model)[key]).toBeNull();
		model.update({ heat: { [key]: second } });
		model.update({ heat: { [key]: null } });
		expect(heatOf(model)[key]).toBeNull();
	});

	it("triggers watchers of a reactive model, also with the first value", async () => {
		const model = reactive(new ObjectModel());
		const seen: Array<unknown> = [];
		stop = watch(() => heatOf(model)[key], (value) => seen.push(value));
		for (const value of [first, second, null]) {
			model.update({ heat: { [key]: value } });
			await nextTick();
		}
		expect(seen).toEqual([first, second, null]);
	});

	it("is still missing in the package, else the extension can go", () => {
		expect(Object.keys(new Heat())).not.toContain(key);
	});

	it("is shown with two decimals, other values are not changed", () => {
		expect([50, 49.9, 49.98].map(value => formatModelValue(key, value))).toEqual(["50.00", "49.90", "49.98"]);
		expect(formatModelValue("coldExtrudeTemperature", 160)).toBe("160");
		expect(formatModelValue(0, 1.5)).toBe("1.5");
	});
});
