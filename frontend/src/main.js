import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import './shared/style.css'

createApp(App).use(createPinia()).mount('#app')
