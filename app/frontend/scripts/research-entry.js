import { createApp } from 'vue'
import Viewer from 'local-viewer'

function embeddedFile(id) {
  const container = document.getElementById(id)
  const bytes = Uint8Array.from(atob(container.textContent), c => c.charCodeAt(0))
  container.remove()
  return new File([bytes], container.dataset.name)
}
const props = { embedded: embeddedFile('statement') }
if (document.getElementById('evidence')) props.evidence = embeddedFile('evidence')
createApp(Viewer, props).mount('#app')
