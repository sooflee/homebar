import HostAuthForm from '../HostAuthForm'
import { usePageTitle } from '../usePageTitle'

export const path = '/login'

export default function LoginPage() {
  usePageTitle('Log in')
  return <HostAuthForm mode="login" />
}
