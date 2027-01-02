import { defineConfig } from 'astro/config'
import svelte from '@astrojs/svelte'

export default defineConfig({
  site: 'https://veeduria.swal.network',
  output: 'static',
  integrations: [svelte()]
})
