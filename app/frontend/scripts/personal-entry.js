import { createApp } from 'vue'
import PersonalAccount from '../src/views/research/PersonalAccount.vue'

const container = document.getElementById('statement')
const bytes = Uint8Array.from(atob(container.textContent), c => c.charCodeAt(0))
const embedded = new File([bytes], container.dataset.name)
container.remove()
createApp(PersonalAccount, { embedded }).mount('#app')
