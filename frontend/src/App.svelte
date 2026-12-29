<script lang="ts">
  import { onMount } from 'svelte'
  import Shell from './components/Shell.svelte'
  import Dashboard from './routes/Dashboard.svelte'
  import Browse from './routes/Browse.svelte'
  import Detail from './routes/Detail.svelte'
  import Editor from './routes/Editor.svelte'
  import Vault from './routes/Vault.svelte'
  import Ops from './routes/Ops.svelte'
  import Duplicates from './routes/Duplicates.svelte'
  import Contradictions from './routes/Contradictions.svelte'
  import Stats from './routes/Stats.svelte'
  import Timeline from './routes/Timeline.svelte'
  import TritaLeLe from './routes/TritaLeLe.svelte'
  import Settings from './routes/Settings.svelte'
  import About from './routes/About.svelte'
  import { parseRoute, type Route } from './lib/router'

  let route = $state<Route>(
    typeof window === 'undefined'
      ? { view: 'dashboard' }
      : parseRoute(),
  )

  onMount(() => {
    route = parseRoute()
    const onHash = () => {
      route = parseRoute()
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  })
</script>

<Shell {route}>
  {#if route.view === 'dashboard'}
    <Dashboard />
  {:else if route.view === 'browse'}
    <Browse />
  {:else if route.view === 'detail'}
    <Detail id={route.id} />
  {:else if route.view === 'editor'}
    {#key route.id ? `edit:${route.id}` : `new:${route.fromId ?? ''}`}
      <Editor id={route.id} fromId={route.fromId} />
    {/key}
  {:else if route.view === 'vault'}
    <Vault />
  {:else if route.view === 'ops'}
    <Ops />
  {:else if route.view === 'contradictions'}
    <Contradictions />
  {:else if route.view === 'duplicates'}
    <Duplicates />
  {:else if route.view === 'stats'}
    <Stats />
  {:else if route.view === 'timeline'}
    <Timeline />
  {:else if route.view === 'tritalele'}
    <TritaLeLe />
  {:else if route.view === 'settings'}
    <Settings />
  {:else if route.view === 'about'}
    <About />
  {/if}
</Shell>
