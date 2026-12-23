import HostAuthForm from '../HostAuthForm'
import { usePageTitle } from '../usePageTitle'

export const path = '/signup'

export default function SignupPage() {
  usePageTitle('Create your bar')
  return <HostAuthForm mode="signup" />
}
