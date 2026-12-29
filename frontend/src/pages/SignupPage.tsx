import HostAuthForm from '../HostAuthForm'
import { usePageTitle } from '../usePageTitle'

export const path = '/signup'

export default function SignupPage() {
  usePageTitle('Create your restaurant')
  return <HostAuthForm mode="signup" />
}
