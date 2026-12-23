import MenuManager from '../MenuManager'
import { usePageTitle } from '../usePageTitle'

export const path = '/staff/menu'

export default function MenuManagerPage() {
  usePageTitle('Menu manager')
  return <MenuManager />
}
