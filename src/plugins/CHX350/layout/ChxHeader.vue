<style scoped>
.header {
	/* Name, status and the right-hand block share one row. The right-hand block (hot-surface sign,
	   chamber, bed and nozzle readings, NOT-AUS) never shrinks; the status takes the free space, and
	   on narrow screens the host line and then the machine name make room for it */
	container-type: inline-size;
	display: flex;
	align-items: center;
	gap: 24px;
	width: 100%;
	height: 100%;
	padding: 0 24px;
	background: var(--surface-card);
	border-bottom: 1px solid var(--border-default);
}
.header__id {
	flex: 0 1 auto;
	min-width: 0;
	max-width: 240px;
}
.header__status {
	flex: 1 1 0;
}
.header__name {
	font: 700 17px/1.2 var(--mp-font-body, sans-serif);
	color: var(--text-strong);
}
.header__host {
	font: 400 12px/1.3 var(--mp-font-mono, monospace);
	color: var(--text-body);
	white-space: nowrap;
	overflow: hidden;
	text-overflow: ellipsis;
}
.header__right {
	flex: none;
	display: flex;
	align-items: center;
	gap: 16px;
}
.temp {
	text-align: right;
	white-space: nowrap;
}
/* Heater readings open the temperature dialog; the padding is the touch target, the negative
   margin keeps the readings where they were */
.temp--heater {
	margin: -6px -10px;
	padding: 6px 10px;
	border: 0;
	border-radius: var(--mp-radius);
	background: none;
	color: inherit;
	font: inherit;
	cursor: pointer;
}
.temp--heater:hover:not(:disabled) {
	background: var(--surface-sunken);
}
.temp--heater:focus-visible {
	outline: 3px solid var(--focus-ring);
	outline-offset: 0;
}
.temp--heater:disabled {
	cursor: default;
}
.divider {
	width: 1px;
	height: 38px;
	background: var(--border-subtle);
}
@container (max-width: 1120px) {
	.header__host {
		display: none;
	}
}
@container (max-width: 940px) {
	.header__id {
		display: none;
	}
}
.hot {
	display: flex;
	align-items: center;
	padding: 6px;
	border-radius: var(--mp-radius);
	background: var(--mp-neutral-200);
	border: 1px solid var(--border-default);
}
</style>

<template>
	<header class="header">
		<div class="header__id" :title="hostname">
			<div class="header__name">{{ machineName }}</div>
			<div class="header__host">{{ hostname }}</div>
		</div>

		<StatusPlate class="header__status" />

		<div class="header__right">
			<div v-if="state.machineIsHot.value" class="hot" :title="$t('plugins.CHX350.header.hot')">
				<svg width="30" height="30" viewBox="0 0 48 48" role="img" :aria-label="$t('plugins.CHX350.header.hot')">
					<path d="M24 4.5 L45.5 42.5 H2.5 Z" fill="#F9A500" stroke="#1A1F24" stroke-width="3.6" stroke-linejoin="round" />
					<rect x="13.4" y="34" width="21.2" height="3.4" fill="#1A1F24" />
					<path d="M17.6 31.4c-2-2.1-2-4.2 0-6.3s2-4.2 0-6.3" fill="none" stroke="#1A1F24" stroke-width="2.5" stroke-linecap="square" />
					<path d="M24 31.4c-2-2.1-2-4.2 0-6.3s2-4.2 0-6.3" fill="none" stroke="#1A1F24" stroke-width="2.5" stroke-linecap="square" />
					<path d="M30.4 31.4c-2-2.1-2-4.2 0-6.3s2-4.2 0-6.3" fill="none" stroke="#1A1F24" stroke-width="2.5" stroke-linecap="square" />
				</svg>
			</div>

			<template v-for="(r, i) in readings" :key="r.key">
				<div v-if="i > 0" class="divider" />
				<button v-if="r.target" type="button" class="temp temp--heater" :disabled="uiStore.uiFrozen"
						:aria-label="heaterAria(r.label, r.current)" @click="heaterTarget = r.target">
					<div class="chx-label">{{ r.label }}</div>
					<div class="chx-value">{{ formatTemp(r.current) }}</div>
					<HeaterStateLabel v-if="r.heater" :heater="r.heater" />
				</button>
				<div v-else class="temp">
					<div class="chx-label">{{ r.label }}</div>
					<div class="chx-value">{{ formatTemp(r.current) }}</div>
				</div>
			</template>

			<HoldButton :label="$t('plugins.CHX350.header.estop')" :hint="$t('plugins.CHX350.header.estopHold')"
						:hold-ms="estopHoldMs" :disabled="uiStore.uiDisconnected" @held="emergencyStop" />
		</div>

		<HeaterDialog :target="heaterTarget" @close="heaterTarget = null" />
	</header>
</template>

<script setup lang="ts">
import type { Heater } from "@duet3d/objectmodel";
import { computed, ref } from "vue";

import i18n from "@/i18n";
import { useMachineStore } from "@/stores/machine";
import { LogLevel, useUiStore } from "@/stores/ui";

import HeaterDialog from "../components/HeaterDialog.vue";
import HeaterStateLabel from "../components/HeaterStateLabel.vue";
import { useMachineState } from "../composables/useMachineState";
import { formatTemp, type HeaterTarget, useTemps } from "../composables/useTemps";
import { useChxSettings } from "../settings";
import HoldButton from "./HoldButton.vue";
import StatusPlate from "./StatusPlate.vue";

const machineStore = useMachineStore();
const uiStore = useUiStore();
const state = useMachineState();
const temps = useTemps();
const { estopHoldMs, support } = useChxSettings();

const machineName = computed(() => support.value.model || machineStore.model.network.name || "CHX 350");
const hostname = computed(() => machineStore.model.network.name || machineStore.model.network.hostname || "");

const chamberLabel = computed(() => temps.chamberSource.value === "szp"
	? i18n.global.t("plugins.CHX350.header.chamberSzp")
	: i18n.global.t("plugins.CHX350.header.chamber"));

/*
 * At most two nozzles print at once, and two readings are all the header has room for. Machines
 * with up to two nozzles always show them; with more, the header shows the nozzles in use, the
 * selected tool's first
 */
const MAX_HEADER_NOZZLES = 2;
const headerNozzles = computed(() => {
	const nozzles = temps.nozzles.value;
	if (nozzles.length <= MAX_HEADER_NOZZLES) {
		return nozzles;
	}
	return nozzles
		.filter((n) => n.inUse)
		.sort((a, b) => Number(b.selected) - Number(a.selected) || a.tool - b.tool)
		.slice(0, MAX_HEADER_NOZZLES);
});

// A single-nozzle machine needs no tool number next to its nozzle
function nozzleLabel(tool: number): string {
	return temps.nozzles.value.length > 1
		? i18n.global.t("plugins.CHX350.header.nozzleTool", { n: tool })
		: i18n.global.t("plugins.CHX350.header.nozzle");
}

/**
 * A reading opens the temperature dialog only when it comes from the sensor of a configured
 * heater. A plain sensor (the SZP coil standing in for the chamber) has nothing to set
 */
function isHeaterReading(index: number | undefined): boolean {
	const heater = (index !== undefined && index >= 0) ? machineStore.model.heat.heaters[index] : null;
	return !!heater && heater.sensor >= 0 && !!machineStore.model.sensors.analog[heater.sensor];
}

interface Reading {
	key: string;
	label: string;
	current: number | null;
	target: HeaterTarget | null;
	/** Heater whose state is shown below the temperature, null for a plain sensor */
	heater: Heater | null;
}
const readings = computed<Array<Reading>>(() => {
	const list: Array<Reading> = [];
	if (temps.chamberSource.value !== "none") {
		const isHeater = temps.chamberSource.value === "heater" && isHeaterReading(machineStore.chamberHeaterMapping[0]?.[0]);
		list.push({ key: "chamber", label: chamberLabel.value, current: temps.chamberCurrent.value, target: isHeater ? { kind: "chamber" } : null, heater: isHeater ? temps.chamberHeater.value : null });
	}
	list.push({
		key: "bed",
		label: i18n.global.t("plugins.CHX350.header.bed"),
		current: temps.bedCurrent.value,
		target: isHeaterReading(machineStore.bedHeaterMapping[0]?.[0]) ? { kind: "bed" } : null,
		heater: temps.bedHeater.value
	});
	for (const n of headerNozzles.value) {
		list.push({
			key: `nozzle${n.heater}`,
			label: nozzleLabel(n.tool),
			current: n.current,
			target: isHeaterReading(n.heater) ? { kind: "nozzle", heater: n.heater, tool: n.tool } : null,
			heater: machineStore.model.heat.heaters[n.heater] ?? null
		});
	}
	return list;
});

const heaterTarget = ref<HeaterTarget | null>(null);
function heaterAria(label: string, current: number | null): string {
	return i18n.global.t("plugins.CHX350.header.setTemp", { heater: label, temp: formatTemp(current) });
}

async function emergencyStop() {
	try {
		await machineStore.sendCode("M112", false, false, true);
	} catch (e) {
		uiStore.log(LogLevel.error, i18n.global.t("plugins.CHX350.header.estop"), String(e));
	}
}
</script>
