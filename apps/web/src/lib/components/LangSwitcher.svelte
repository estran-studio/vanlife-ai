<script lang="ts">
	import { currentLang, setLang, type Lang } from '$lib/regions/i18n';

	const langs: Lang[] = ['fr', 'en'];
</script>

<div class="lang-switcher" role="group" aria-label="language">
	{#each langs as lang}
		<button
			type="button"
			class:active={$currentLang === lang}
			on:click={() => setLang(lang)}
		>
			{lang.toUpperCase()}
		</button>
	{/each}
</div>

<style>
	.lang-switcher {
		display: inline-flex;
		gap: 2px;
		background: rgba(0, 0, 0, 0.4);
		border: 1px solid rgba(255, 255, 255, 0.12);
		border-radius: 6px;
		overflow: hidden;
	}
	button {
		all: unset;
		padding: 3px 8px;
		font-size: 0.7rem;
		font-weight: 600;
		color: #aaa;
		cursor: pointer;
		letter-spacing: 0.04em;
		transition: background 0.15s, color 0.15s;
	}
	button:hover {
		color: #fff;
	}
	button.active {
		background: #ff5500;
		color: #1a1a2e;
	}
</style>
