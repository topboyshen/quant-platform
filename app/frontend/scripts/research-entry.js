import { createApp } from 'vue'
import Viewer from 'local-viewer'

const container = document.getElementById('statement')
const bytes = Uint8Array.from(atob(container.textContent), c => c.charCodeAt(0))
const embedded = new File([bytes], container.dataset.name)
container.remove()
createApp(Viewer, { embedded }).mount('#app')
