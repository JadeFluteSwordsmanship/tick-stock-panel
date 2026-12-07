import { createRoot } from 'react-dom/client'
import { MacroCockpit } from './MacroCockpit'

const extension = {
  id: 'macro.cockpit',
  apiVersion: 1 as const,
  routes: [{
    id: 'macro-cockpit',
    path: '/macro',
    mount: (el: HTMLElement) => {
      const root = createRoot(el)
      root.render(<MacroCockpit />)
      return () => root.unmount()
    },
  }],
  navigation: [{ id: 'macro-cockpit', routeId: 'macro-cockpit', label: '宏观', icon: 'Globe' }],
}

export default extension
