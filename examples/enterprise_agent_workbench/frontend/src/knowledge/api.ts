import { request } from '../shared/http'

export interface Citation {
  id: string
  document_id: string
  title: string
  heading: string
  owner: string
  updated: string
  excerpt: string
}

export interface Answer {
  conversation_id: string
  answer: string
  citations: Citation[]
}

export interface Document {
  id: string
  title: string
  owner: string
  updated: string
}

const unreachable = 'Could not reach the knowledge service. Is the backend running?'

export function listDocuments(): Promise<Document[]> {
  return request<Document[]>('/knowledge/documents', unreachable)
}

export function ask(question: string, conversationId: string | null): Promise<Answer> {
  return request<Answer>('/knowledge/chat', unreachable, {
    method: 'POST',
    body: JSON.stringify({ question, conversation_id: conversationId }),
  })
}