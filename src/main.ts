import { mount } from 'svelte';
import './app.css';
import App from './App.svelte';
import { applyTheme, theme } from './lib/stores/theme.svelte';

// Tema ANTES de montar: el primer fotograma ya sale con el tema guardado.
applyTheme(theme.current);

export default mount(App, { target: document.getElementById('app')! });
