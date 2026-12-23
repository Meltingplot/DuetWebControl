<style scoped>
.state {
	font: 600 11px/1.2 var(--mp-font-body, sans-serif);
	letter-spacing: 0.04em;
	white-space: nowrap;
	color: var(--text-body);
}
.state--active {
	color: var(--text-warning);
}
.state--fault {
	color: rgb(var(--v-theme-error));
}
</style>

<template>
	<div class="state" :class="`state--${heater.state}`">{{ text }}</div>
</template>

<script setup lang="ts">
import { HeaterState, type Heater } from "@duet3d/objectmodel";
import { computed } from "vue";

import i18n from "@/i18n";

import { formatTemp } from "../composables/useTemps";

const props = defineProps<{
	heater: Heater;
}>();

/** State of the heater with the setpoint that applies to it, e.g. "Standby 215 °C" */
const text = computed(() => {
	const h = props.heater;
	const name = i18n.global.t(`plugins.CHX350.heaterState.${h.state}`);
	const setpoint = h.state === HeaterState.active ? h.active : (h.state === HeaterState.standby ? h.standby : 0);
	return setpoint > 0 ? `${name} ${formatTemp(setpoint, 0)}` : name;
});
</script>
