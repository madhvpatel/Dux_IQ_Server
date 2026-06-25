import React, { useState, useRef, useEffect } from 'react';
import {
  View, Text, TouchableOpacity, Modal, ScrollView,
  StyleSheet, Dimensions, TextInput, KeyboardAvoidingView, Platform,
  ActivityIndicator,
} from 'react-native';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { Colors } from '../constants/colors';
import { api, ContextObject, ChatHistoryItem } from '../services/api';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface Settlement {
  id: number;
  amount: number;
  status: string;
  date: string | null;
}

interface Message {
  id: string;
  role: 'bot' | 'user' | 'system';
  content: string;
  msgType: 'text' | 'followups' | 'thinking' | 'resolution' | 'ticket_offer' | 'ticket_created' | 'rating' | 'ended';
  followUps?: string[];
}

interface DuxIQChatProps {
  visible: boolean;
  onClose: () => void;
  merchantId: string;
  settlement?: Settlement;    // if opened from a specific settlement row
  initialPrompt?: string;     // auto-send this prompt when chat opens
  onFirstMessage?: () => void; // called once when the user sends their first manual message
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function fmtAmount(n: number) {
  return '₹' + n.toLocaleString('en-IN', { maximumFractionDigits: 0 });
}

function fmtDate(d: string | null) {
  if (!d) return '';
  try {
    return new Date(d).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
  } catch { return d; }
}

function renderInlineMarkdown(text: string, textStyle: object, strongStyle: object) {
  const normalized = text.replace(/\\\*/g, '\u0000');
  const parts = normalized.split(/(\*\*[^*]+\*\*)/g).filter(Boolean);

  return parts.map((part, index) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return (
        <Text key={`md-strong-${index}`} style={[textStyle, strongStyle]}>
          {part.slice(2, -2).replace(/\u0000/g, '*')}
        </Text>
      );
    }

    return (
      <Text key={`md-text-${index}`} style={textStyle}>
        {part.replace(/\u0000/g, '*')}
      </Text>
    );
  });
}

function looksLikeTableRow(line: string) {
  const trimmed = line.trim();
  return trimmed.includes('|') && trimmed.split('|').length >= 2;
}

function isMarkdownTable(lines: string[]) {
  return (
    lines.length >= 2 &&
    lines.every(looksLikeTableRow) &&
    /^\|?[-\s:|]+\|?$/.test(lines[1].trim())
  );
}

function parseMarkdownTableRow(line: string) {
  const trimmed = line.trim();
  const normalized = trimmed.startsWith('|') ? trimmed.slice(1) : trimmed;
  const withoutTrailing = normalized.endsWith('|') ? normalized.slice(0, -1) : normalized;

  return withoutTrailing.split('|').map(cell => cell.trim());
}

type TableAlign = 'left' | 'center' | 'right';

function parseMarkdownTableAlignments(separatorLine: string): TableAlign[] {
  return parseMarkdownTableRow(separatorLine).map(cell => {
    const trimmed = cell.trim();
    const left = trimmed.startsWith(':');
    const right = trimmed.endsWith(':');
    if (left && right) return 'center';
    if (right) return 'right';
    return 'left';
  });
}

function isStatusLikeCell(header: string, value: string) {
  const normalizedHeader = header.toLowerCase();
  const normalizedValue = value.trim().toUpperCase();
  const statusHeaders = ['status', 'settlement status', 'payment status'];
  const statusValues = ['SUCCESS', 'FAILED', 'SETTLED', 'PENDING', 'HELD', 'PROCESSED'];

  return statusHeaders.includes(normalizedHeader) && statusValues.includes(normalizedValue);
}

function getStatusPillStyle(value: string) {
  const normalized = value.trim().toUpperCase();

  if (['SUCCESS', 'SETTLED', 'PROCESSED'].includes(normalized)) {
    return { bg: Colors.successLight, text: Colors.success };
  }
  if (['FAILED'].includes(normalized)) {
    return { bg: Colors.dangerLight, text: Colors.danger };
  }
  if (['HELD', 'PENDING'].includes(normalized)) {
    return { bg: Colors.warningLight, text: Colors.warning };
  }

  return { bg: Colors.primaryBg, text: Colors.textMain };
}

function getTableCellTextStyle(alignment: TableAlign) {
  if (alignment === 'right') return ss.tableCellTextRight;
  if (alignment === 'center') return ss.tableCellTextCenter;
  return ss.tableCellTextLeft;
}

function getTableHeaderTextStyle(alignment: TableAlign) {
  if (alignment === 'right') return ss.tableHeaderTextRight;
  if (alignment === 'center') return ss.tableHeaderTextCenter;
  return ss.tableHeaderTextLeft;
}

function normalizeHeader(header: string) {
  return header.trim().toLowerCase();
}

function getCardTableKind(headers: string[]) {
  const normalized = headers.map(normalizeHeader);
  const isTransactionTable =
    normalized.includes('date') &&
    normalized.some(h => h.includes('amount')) &&
    normalized.includes('status') &&
    (normalized.includes('rrn') || normalized.includes('response code') || normalized.includes('channel'));

  const isSettlementTable =
    normalized.includes('date') &&
    normalized.some(h => h.includes('gross')) &&
    normalized.some(h => h.includes('net')) &&
    normalized.some(h => h.includes('mdr') || h.includes('gst') || h.includes('settlement status'));

  if (isTransactionTable) return 'transaction';
  if (isSettlementTable) return 'settlement';
  return null;
}

function getCardAccentColor(kind: 'transaction' | 'settlement', status: string) {
  const normalized = status.trim().toUpperCase();
  if (['FAILED'].includes(normalized)) return Colors.danger;
  if (['HELD', 'PENDING'].includes(normalized)) return Colors.warning;
  if (['SUCCESS', 'SETTLED', 'PROCESSED'].includes(normalized)) return Colors.success;
  return kind === 'transaction' ? Colors.primary : '#0F766E';
}

function findColumnIndex(headers: string[], candidates: string[]) {
  const normalized = headers.map(normalizeHeader);
  return normalized.findIndex(header => candidates.includes(header));
}

function compactCardFields(headers: string[], row: string[], excludedIndexes: number[]) {
  return headers
    .map((header, index) => ({ header, value: row[index] ?? '', index }))
    .filter(item => item.value && !excludedIndexes.includes(item.index));
}

function CardTable({
  kind,
  headers,
  body,
}: {
  kind: 'transaction' | 'settlement';
  headers: string[];
  body: string[][];
}) {
  const dateIndex = findColumnIndex(headers, ['date']);
  const amountIndex = kind === 'transaction'
    ? findColumnIndex(headers, ['amount ₹', 'amount', 'gross amount', 'gross ₹'])
    : findColumnIndex(headers, ['net payout', 'net amount', 'net ₹', 'net']);
  const statusIndex = kind === 'transaction'
    ? findColumnIndex(headers, ['status'])
    : Math.max(findColumnIndex(headers, ['settlement status']), findColumnIndex(headers, ['status']));
  const titleIndex = kind === 'transaction'
    ? Math.max(findColumnIndex(headers, ['rrn']), findColumnIndex(headers, ['channel']))
    : Math.max(findColumnIndex(headers, ['terminal id']), findColumnIndex(headers, ['terminal']));

  return (
    <View style={ss.cardTableWrap} testID={`dux-iq-${kind}-cards`}>
      <View style={ss.tableToolbar}>
        <Text style={ss.tableToolbarText}>{kind === 'transaction' ? 'Transaction view' : 'Settlement view'}</Text>
      </View>
      <View style={ss.cardList}>
        {body.map((row, rowIndex) => {
          const status = statusIndex >= 0 ? (row[statusIndex] ?? '') : '';
          const accent = getCardAccentColor(kind, status);
          const title = titleIndex >= 0 ? (row[titleIndex] ?? '') : `${kind} ${rowIndex + 1}`;
          const amount = amountIndex >= 0 ? (row[amountIndex] ?? '') : '';
          const date = dateIndex >= 0 ? (row[dateIndex] ?? '') : '';
          const excluded = [dateIndex, amountIndex, statusIndex, titleIndex].filter(index => index >= 0);
          const details = compactCardFields(headers, row, excluded);

          return (
            <View key={`card-${rowIndex}`} style={ss.recordCard} testID={`dux-iq-${kind}-card-${rowIndex}`}>
              <View style={[ss.recordCardAccent, { backgroundColor: accent }]} />
              <View style={ss.recordCardBody}>
                <View style={ss.recordCardTop}>
                  <View style={ss.recordCardTitleBlock}>
                    <Text style={ss.recordCardTitle}>{title || `${kind} ${rowIndex + 1}`}</Text>
                    {!!date && <Text style={ss.recordCardMeta}>{date}</Text>}
                  </View>
                  <View style={ss.recordCardRight}>
                    {!!amount && <Text style={ss.recordCardAmount}>{amount}</Text>}
                    {!!status && (
                      <View style={[ss.statusPill, { backgroundColor: getStatusPillStyle(status).bg }, ss.statusPillRight]}>
                        <Text style={[ss.statusPillText, { color: getStatusPillStyle(status).text }]}>{status}</Text>
                      </View>
                    )}
                  </View>
                </View>
                <View style={ss.recordCardFields}>
                  {details.map(detail => (
                    <View key={`${rowIndex}-${detail.index}`} style={ss.recordField}>
                      <Text style={ss.recordFieldLabel}>{detail.header}</Text>
                      <Text style={ss.recordFieldValue}>{detail.value}</Text>
                    </View>
                  ))}
                </View>
              </View>
            </View>
          );
        })}
      </View>
    </View>
  );
}

function MarkdownTable({ lines }: { lines: string[] }) {
  const [headerLine, separatorLine, ...bodyLines] = lines;
  const header = parseMarkdownTableRow(headerLine);
  const body = bodyLines.map(parseMarkdownTableRow);
  const alignments = parseMarkdownTableAlignments(separatorLine);
  const cardKind = getCardTableKind(header);

  if (cardKind) {
    return (
      <View>
        <View style={ss.detectedBanner} testID="dux-iq-table-detected">
          <Text style={ss.detectedBannerText}>Formatted {cardKind} table</Text>
        </View>
        <CardTable kind={cardKind} headers={header} body={body} />
      </View>
    );
  }

  return (
    <View>
      <View style={ss.detectedBanner} testID="dux-iq-table-detected">
        <Text style={ss.detectedBannerText}>Formatted table</Text>
      </View>
      <View style={ss.tableWrap} testID="dux-iq-markdown-table">
      <View style={ss.tableToolbar}>
        <Text style={ss.tableToolbarText}>Table view</Text>
      </View>
      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        style={ss.tableScroll}
        contentContainerStyle={ss.tableScrollContent}
      >
        <View style={ss.table}>
          <View style={[ss.tableRow, ss.tableHeaderRow]}>
            {header.map((cell, index) => (
              <View key={`th-${index}`} style={[ss.tableCell, ss.tableHeaderCell, index === header.length - 1 && ss.tableCellLast]}>
                <Text style={[ss.tableHeaderTextBase, getTableHeaderTextStyle(alignments[index] ?? 'left')]}>
                  {renderInlineMarkdown(cell, ss.tableHeaderTextBase, ss.botTextStrong)}
                </Text>
              </View>
            ))}
          </View>
          {body.map((row, rowIndex) => (
            <View key={`tr-${rowIndex}`} style={[ss.tableRow, rowIndex % 2 === 0 ? ss.tableBodyRow : ss.tableBodyRowAlt]}>
              {row.map((cell, cellIndex) => {
                const alignment = alignments[cellIndex] ?? 'left';
                const pillStyle = getStatusPillStyle(cell);

                return (
                  <View key={`td-${rowIndex}-${cellIndex}`} style={[ss.tableCell, cellIndex === row.length - 1 ? ss.tableCellLast : null]}>
                    {isStatusLikeCell(header[cellIndex] ?? '', cell) ? (
                      <View style={[ss.statusPill, { backgroundColor: pillStyle.bg }, alignment === 'right' ? ss.statusPillRight : alignment === 'center' ? ss.statusPillCenter : null]}>
                        <Text style={[ss.statusPillText, { color: pillStyle.text }]}>{cell}</Text>
                      </View>
                    ) : (
                      <Text style={[ss.tableCellTextBase, getTableCellTextStyle(alignment)]}>
                        {renderInlineMarkdown(cell, ss.tableCellTextBase, ss.botTextStrong)}
                      </Text>
                    )}
                  </View>
                );
              })}
            </View>
          ))}
        </View>
      </ScrollView>
      </View>
    </View>
  );
}

function MarkdownMessage({ content }: { content: string }) {
  const lines = content.replace(/\r\n/g, '\n').split('\n');
  const blocks: React.ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    const tableLines: string[] = [];
    while (i < lines.length && looksLikeTableRow(lines[i])) {
      tableLines.push(lines[i]);
      i += 1;
    }
    if (isMarkdownTable(tableLines)) {
      blocks.push(<MarkdownTable key={`table-${blocks.length}`} lines={tableLines} />);
      continue;
    }
    if (tableLines.length) {
      tableLines.forEach(rawLine => {
        blocks.push(
          <Text key={`p-${blocks.length}`} style={ss.botParagraph}>
            {renderInlineMarkdown(rawLine, ss.botText, ss.botTextStrong)}
          </Text>,
        );
      });
      continue;
    }

    if (/^#{1,3}\s+/.test(trimmed)) {
      const level = trimmed.match(/^#+/)?.[0].length ?? 1;
      const headingText = trimmed.replace(/^#{1,3}\s+/, '');
      blocks.push(
        <Text
          key={`h-${blocks.length}`}
          style={[ss.botHeading, level === 1 ? ss.botHeadingLg : level === 2 ? ss.botHeadingMd : ss.botHeadingSm]}
        >
          {renderInlineMarkdown(headingText, ss.botHeadingText, ss.botHeadingStrong)}
        </Text>,
      );
      i += 1;
      continue;
    }

    if (/^>\s+/.test(trimmed)) {
      blocks.push(
        <View key={`quote-${blocks.length}`} style={ss.quoteWrap}>
          <Text style={ss.quoteText}>
            {renderInlineMarkdown(trimmed.replace(/^>\s+/, ''), ss.quoteText, ss.botTextStrong)}
          </Text>
        </View>,
      );
      i += 1;
      continue;
    }

    if (/^[-*]\s+/.test(trimmed)) {
      const listItems: string[] = [];
      while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
        listItems.push(lines[i].trim().replace(/^[-*]\s+/, ''));
        i += 1;
      }
      blocks.push(
        <View key={`ul-${blocks.length}`} style={ss.listWrap}>
          {listItems.map((item, index) => (
            <View key={`ul-item-${index}`} style={ss.listRow}>
              <Text style={ss.listBullet}>{'\u2022'}</Text>
              <Text style={ss.listText}>{renderInlineMarkdown(item, ss.listText, ss.botTextStrong)}</Text>
            </View>
          ))}
        </View>,
      );
      continue;
    }

    if (/^\d+\.\s+/.test(trimmed)) {
      const listItems: string[] = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        listItems.push(lines[i].trim());
        i += 1;
      }
      blocks.push(
        <View key={`ol-${blocks.length}`} style={ss.listWrap}>
          {listItems.map((item, index) => {
            const [, marker, body] = item.match(/^(\d+)\.\s+(.*)$/) ?? [];
            return (
              <View key={`ol-item-${index}`} style={ss.listRow}>
                <Text style={ss.listNumber}>{marker}.</Text>
                <Text style={ss.listText}>{renderInlineMarkdown(body, ss.listText, ss.botTextStrong)}</Text>
              </View>
            );
          })}
        </View>,
      );
      continue;
    }

    const paragraphLines = [trimmed];
    i += 1;
    while (i < lines.length && lines[i].trim() && !/^#{1,3}\s+/.test(lines[i].trim()) && !/^>\s+/.test(lines[i].trim()) && !/^[-*]\s+/.test(lines[i].trim()) && !/^\d+\.\s+/.test(lines[i].trim()) && !looksLikeTableRow(lines[i])) {
      paragraphLines.push(lines[i].trim());
      i += 1;
    }
    blocks.push(
      <Text key={`p-${blocks.length}`} style={ss.botParagraph}>
        {renderInlineMarkdown(paragraphLines.join(' '), ss.botText, ss.botTextStrong)}
      </Text>,
    );
  }

  return <View style={ss.markdownWrap}>{blocks}</View>;
}

const STATUS_COLOR: Record<string, string> = {
  PROCESSED: Colors.success,
  SETTLED: Colors.success,
  HELD: Colors.warning,
  PENDING: '#3B82F6',
  FAILED: Colors.danger,
};

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export default function DuxIQChat({ visible, onClose, merchantId, settlement, initialPrompt, onFirstMessage }: DuxIQChatProps) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [phase, setPhase] = useState<'chat' | 'resolution' | 'ticket_offer' | 'rating' | 'ended'>('chat');
  const [input, setInput] = useState('');
  const [thinking, setThinking] = useState(false);
  const [rating, setRating] = useState(0);
  const [chatHistory, setChatHistory] = useState<ChatHistoryItem[]>([]);
  const scrollRef = useRef<ScrollView>(null);
  const firstMsgFiredRef = useRef(false);

  // Reset and seed opening message when modal opens
  useEffect(() => {
    if (!visible) return;
    setInput('');
    setRating(0);
    setPhase('chat');
    setThinking(false);
    setChatHistory([]);
    firstMsgFiredRef.current = false;

    if (settlement) {
      const greeting = `Settlement #${settlement.id} loaded — ${fmtAmount(settlement.amount)}, ${settlement.status}.${settlement.date ? ' Expected ' + fmtDate(settlement.date) + '.' : ''} What would you like to know?`;
      setMessages([{
        id: 'greeting',
        role: 'bot',
        content: greeting,
        msgType: 'followups',
        followUps: [
          'Why is this less than the gross amount?',
          'What fees were deducted?',
          'Is this settlement delayed?',
          'How does this compare to last month?',
        ],
      }]);
    } else {
      setMessages([{
        id: 'greeting',
        role: 'bot',
        content: 'Hi! I\'m DUX IQ. Ask me anything about your settlements, payouts, or transactions.',
        msgType: 'followups',
        followUps: [
          'Show my recent settlements',
          'Why did my payout drop this month?',
          'Are any settlements overdue?',
          'What fees were deducted recently?',
        ],
      }]);
    }
  }, [visible, settlement?.id]);

  // Auto-send initialPrompt after greeting renders
  useEffect(() => {
    if (visible && initialPrompt) {
      const timer = setTimeout(() => sendMessage(initialPrompt, true), 400);
      return () => clearTimeout(timer);
    }
  }, [visible, initialPrompt]); // eslint-disable-line react-hooks/exhaustive-deps

  const scrollToEnd = () =>
    setTimeout(() => scrollRef.current?.scrollToEnd({ animated: true }), 100);

  // ---------------------------------------------------------------------------
  // API send
  // ---------------------------------------------------------------------------

  const sendMessage = async (text: string, isAutoSent = false) => {
    const prompt = text.trim();
    if (!prompt || thinking || phase !== 'chat') return;
    setInput('');

    if (!isAutoSent && !firstMsgFiredRef.current) {
      firstMsgFiredRef.current = true;
      onFirstMessage?.();
    }

    const userMsg: Message = { id: `u-${Date.now()}`, role: 'user', content: prompt, msgType: 'text' };
    setMessages(prev => [...prev, userMsg]);
    setThinking(true);
    scrollToEnd();

    const contextObject: ContextObject | undefined = settlement
      ? {
          type: 'settlement',
          id: String(settlement.id),
          metadata: {
            amount: settlement.amount,
            status: settlement.status,
            date: settlement.date ?? undefined,
          },
        }
      : undefined;

    try {
      const data = settlement
        ? await api.askSettlement({ merchantId, prompt, contextObject, history: chatHistory })
        : await api.ask({ merchantId, prompt, history: chatHistory });

      const botMsg: Message = {
        id: `b-${Date.now()}`,
        role: 'bot',
        content: data.answer || 'I could not find an answer. Please try again.',
        msgType: data.follow_ups?.length ? 'followups' : 'text',
        followUps: data.follow_ups || [],
      };

      setMessages(prev => [...prev, botMsg]);
      setChatHistory(prev => [
        ...prev,
        { role: 'user', content: prompt },
        { role: 'assistant', content: data.answer || '' },
      ]);
    } catch (err) {
      setMessages(prev => [...prev, {
        id: `err-${Date.now()}`,
        role: 'bot',
        content: 'Something went wrong — please check your connection and try again.',
        msgType: 'text',
      }]);
    } finally {
      setThinking(false);
      scrollToEnd();
    }
  };

  // ---------------------------------------------------------------------------
  // Resolution / ticket / rating flow
  // ---------------------------------------------------------------------------

  const handleResolution = (resolved: boolean) => {
    if (resolved) {
      setMessages(prev => [...prev,
        { id: `u-${Date.now()}`, role: 'user', content: 'Yes', msgType: 'text' },
        { id: `b-${Date.now()}`, role: 'bot', content: "Great! I'm glad I could help.", msgType: 'text' },
        { id: `rt-${Date.now()}`, role: 'bot', content: 'Please rate your experience', msgType: 'rating' },
      ]);
      setPhase('rating');
    } else {
      setMessages(prev => [...prev,
        { id: `u-${Date.now()}`, role: 'user', content: 'No', msgType: 'text' },
        { id: `b-${Date.now()}`, role: 'bot', content: 'Got it — the issue is still not resolved.\n\nWould you like me to raise a support ticket?', msgType: 'ticket_offer' },
      ]);
      setPhase('ticket_offer');
    }
    scrollToEnd();
  };

  const handleTicketOffer = (raise: boolean) => {
    if (raise) {
      const now = new Date();
      const pad = (n: number) => String(n).padStart(2, '0');
      const ticketId = `ICICI${pad(now.getDate())}${pad(now.getMonth()+1)}${String(now.getFullYear()).slice(-2)}${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}00001`;
      setMessages(prev => [...prev,
        { id: `u-${Date.now()}`, role: 'user', content: 'Yes, raise a ticket', msgType: 'text' },
        { id: `b-${Date.now()}`, role: 'bot', content: `Your support ticket has been created.\n\nTicket ID: ${ticketId}\n\nOur team will update you shortly.`, msgType: 'ticket_created' },
        { id: `rt-${Date.now()}`, role: 'bot', content: 'Please rate your experience', msgType: 'rating' },
      ]);
      setPhase('rating');
    } else {
      setMessages(prev => [...prev,
        { id: `u-${Date.now()}`, role: 'user', content: 'No', msgType: 'text' },
        { id: `b-${Date.now()}`, role: 'bot', content: 'Alright. Is there anything else I can help with?', msgType: 'text' },
      ]);
      setPhase('chat');
    }
    scrollToEnd();
  };

  const handleRating = (stars: number) => {
    setRating(stars);
    setTimeout(() => {
      setMessages(prev => [...prev,
        { id: `end-${Date.now()}`, role: 'system', content: 'Chat has ended', msgType: 'ended' },
      ]);
      setPhase('ended');
      scrollToEnd();
    }, 400);
  };

  // ---------------------------------------------------------------------------
  // Render helpers
  // ---------------------------------------------------------------------------

  const isLastBotMsg = (id: string) => {
    const botMsgs = messages.filter(m => m.role === 'bot');
    return botMsgs.length > 0 && botMsgs[botMsgs.length - 1].id === id;
  };

  const renderMessage = (msg: Message) => {
    switch (msg.msgType) {
      case 'text':
      case 'ticket_created':
        return msg.role === 'user' ? (
          <View key={msg.id} style={ss.userRow}>
            <View style={ss.userBubble}><Text style={ss.userText}>{msg.content}</Text></View>
          </View>
        ) : (
          <View key={msg.id} style={ss.botRow}>
            <View style={ss.botBubble}><MarkdownMessage content={msg.content} /></View>
          </View>
        );

      case 'followups':
        return (
          <View key={msg.id} style={ss.botRow}>
            <View style={ss.botBubble}>
              <MarkdownMessage content={msg.content} />
              {/* Show chips only on the last bot message and when not thinking */}
              {isLastBotMsg(msg.id) && !thinking && phase === 'chat' && (msg.followUps?.length ?? 0) > 0 && (
                <View style={ss.chipsWrap}>
                  {msg.followUps!.map((chip, i) => (
                    <TouchableOpacity key={i} testID={`dux-iq-followup-${i}`} style={ss.chip} onPress={() => sendMessage(chip)}>
                      <Text style={ss.chipText}>{chip}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              )}
            </View>
          </View>
        );

      case 'resolution':
        return (
          <View key={msg.id} style={ss.botRow}>
            <View style={ss.botBubble}>
              <MarkdownMessage content={msg.content} />
              {phase === 'resolution' && (
                <View style={ss.actionRow}>
                  <TouchableOpacity style={ss.actionBtn} testID="dux-iq-resolution-yes" onPress={() => handleResolution(true)}>
                    <Text style={ss.actionBtnText}>Yes</Text>
                  </TouchableOpacity>
                  <TouchableOpacity style={ss.actionBtn} testID="dux-iq-resolution-no" onPress={() => handleResolution(false)}>
                    <Text style={ss.actionBtnText}>No</Text>
                  </TouchableOpacity>
                </View>
              )}
            </View>
          </View>
        );

      case 'ticket_offer':
        return (
          <View key={msg.id} style={ss.botRow}>
            <View style={ss.botBubble}>
              <MarkdownMessage content={msg.content} />
              {phase === 'ticket_offer' && (
                <View style={ss.actionRow}>
                  <TouchableOpacity style={ss.actionBtn} testID="dux-iq-ticket-yes" onPress={() => handleTicketOffer(true)}>
                    <Text style={ss.actionBtnText}>Yes</Text>
                  </TouchableOpacity>
                  <TouchableOpacity style={ss.actionBtn} testID="dux-iq-ticket-no" onPress={() => handleTicketOffer(false)}>
                    <Text style={ss.actionBtnText}>No</Text>
                  </TouchableOpacity>
                </View>
              )}
            </View>
          </View>
        );

      case 'rating':
        return (
          <View key={msg.id} style={ss.botRow}>
            <View style={ss.botBubble}>
              <MarkdownMessage content={msg.content} />
              <View style={ss.starsRow}>
                {[1,2,3,4,5].map(star => (
                  <TouchableOpacity key={star} testID={`star-rating-${star}`} onPress={() => phase === 'rating' && handleRating(star)} disabled={phase !== 'rating'}>
                    <MaterialCommunityIcons name={star <= rating ? 'star' : 'star-outline'} size={30} color={star <= rating ? '#D97706' : Colors.textLight} />
                  </TouchableOpacity>
                ))}
              </View>
            </View>
          </View>
        );

      case 'ended':
        return (
          <View key={msg.id} style={ss.endedRow}>
            <Text style={ss.endedText}>{msg.content}</Text>
          </View>
        );

      default:
        return null;
    }
  };

  // ---------------------------------------------------------------------------
  // Render
  // ---------------------------------------------------------------------------

  return (
    <Modal visible={visible} transparent animationType="slide" testID="dux-iq-chat-modal">
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <View style={ss.overlay}>
          <View style={ss.container}>

            {/* Header */}
            <View style={ss.header}>
              <View style={ss.headerLeft}>
                <View style={ss.logoRow}>
                  <Text style={ss.duxText}>DUX</Text>
                  <Text style={ss.iqSuperText}>®</Text>
                  <Text style={ss.iqText}>IQ</Text>
                </View>
                {settlement && (
                  <View style={ss.settlementPill}>
                    <Text style={ss.settlementPillText}>#{settlement.id}</Text>
                    <View style={[ss.statusDot, { backgroundColor: STATUS_COLOR[settlement.status] ?? Colors.textMuted }]} />
                    <Text style={[ss.settlementPillStatus, { color: STATUS_COLOR[settlement.status] ?? Colors.textMuted }]}>
                      {settlement.status}
                    </Text>
                  </View>
                )}
              </View>
              <TouchableOpacity onPress={onClose} testID="dux-iq-close" style={ss.closeBtn}>
                <MaterialCommunityIcons name="close" size={22} color={Colors.textMain} />
              </TouchableOpacity>
            </View>

            {/* Messages */}
            <ScrollView
              ref={scrollRef}
              testID="dux-iq-messages"
              style={ss.msgArea}
              contentContainerStyle={ss.msgContent}
              onContentSizeChange={() => scrollRef.current?.scrollToEnd({ animated: true })}
              showsVerticalScrollIndicator={false}
              keyboardShouldPersistTaps="handled"
            >
              {messages.map(renderMessage)}

              {/* Thinking indicator */}
              {thinking && (
                <View style={ss.botRow}>
                  <View style={[ss.botBubble, ss.thinkingBubble]}>
                    <ActivityIndicator size="small" color={Colors.primary} />
                    <Text style={ss.thinkingText}>Thinking…</Text>
                  </View>
                </View>
              )}

              {/* "Did this resolve your issue?" — shown after last bot message in chat phase */}
              {!thinking && phase === 'chat' && messages.filter(m => m.role === 'user').length > 0 && messages.filter(m => m.role === 'bot').length > 1 && (
                <View style={ss.resolveRow}>
                  <Text style={ss.resolveText}>Did this resolve your issue?</Text>
                  <TouchableOpacity testID="dux-iq-resolve-yes" style={ss.resolveBtn} onPress={() => { setPhase('resolution'); handleResolution(true); }}>
                    <Text style={ss.resolveBtnText}>Yes</Text>
                  </TouchableOpacity>
                  <TouchableOpacity testID="dux-iq-resolve-no" style={ss.resolveBtn} onPress={() => { setPhase('resolution'); handleResolution(false); }}>
                    <Text style={ss.resolveBtnText}>No</Text>
                  </TouchableOpacity>
                </View>
              )}
            </ScrollView>

            {/* Input row */}
            {phase === 'chat' && (
              <View style={ss.inputRow}>
                <TextInput
                  style={ss.input}
                  testID="dux-iq-chat-input"
                  value={input}
                  onChangeText={setInput}
                  placeholder="Ask about this settlement…"
                  placeholderTextColor={Colors.textLight}
                  editable={!thinking}
                  onSubmitEditing={() => sendMessage(input)}
                  returnKeyType="send"
                  multiline={false}
                />
                <TouchableOpacity
                  testID="dux-iq-chat-send"
                  style={[ss.sendBtn, (!input.trim() || thinking) && ss.sendBtnDisabled]}
                  onPress={() => sendMessage(input)}
                  disabled={!input.trim() || thinking}
                >
                  <MaterialCommunityIcons name="send" size={20} color={Colors.white} />
                </TouchableOpacity>
              </View>
            )}
          </View>
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const { height: SCREEN_H } = Dimensions.get('window');

const ss = StyleSheet.create({
  overlay: {
    flex: 1,
    backgroundColor: Colors.overlay,
    justifyContent: 'flex-end',
  },
  container: {
    height: SCREEN_H * 0.88,
    backgroundColor: Colors.white,
    borderTopLeftRadius: 24,
    borderTopRightRadius: 24,
    overflow: 'hidden',
  },
  // Header
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 20,
    paddingVertical: 14,
    borderBottomWidth: 1,
    borderBottomColor: Colors.border,
    backgroundColor: '#FFF7ED',
  },
  headerLeft: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    flex: 1,
  },
  logoRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
  },
  duxText: {
    fontSize: 20,
    fontWeight: '900',
    color: '#C2410C',
    letterSpacing: 1,
  },
  iqSuperText: {
    fontSize: 9,
    color: Colors.textMuted,
    marginTop: -1,
  },
  iqText: {
    fontSize: 20,
    fontWeight: '900',
    color: '#16A34A',
    letterSpacing: 1,
  },
  settlementPill: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: Colors.white,
    borderRadius: 20,
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderWidth: 1,
    borderColor: Colors.border,
    gap: 5,
  },
  settlementPillText: {
    fontSize: 12,
    fontWeight: '700',
    color: Colors.textMain,
  },
  statusDot: {
    width: 6,
    height: 6,
    borderRadius: 3,
  },
  settlementPillStatus: {
    fontSize: 11,
    fontWeight: '700',
    letterSpacing: 0.3,
  },
  closeBtn: {
    width: 36,
    height: 36,
    borderRadius: 18,
    backgroundColor: '#F5F5F4',
    alignItems: 'center',
    justifyContent: 'center',
  },
  // Messages
  msgArea: {
    flex: 1,
  },
  msgContent: {
    padding: 16,
    paddingBottom: 24,
  },
  botRow: {
    alignItems: 'flex-start',
    marginBottom: 12,
  },
  botBubble: {
    backgroundColor: '#F5F5F4',
    borderRadius: 16,
    borderTopLeftRadius: 4,
    padding: 14,
    maxWidth: '85%',
    borderWidth: 1,
    borderColor: Colors.border,
  },
  botText: {
    fontSize: 14,
    color: Colors.textMain,
    lineHeight: 21,
  },
  botTextStrong: {
    fontWeight: '800',
    color: Colors.textMain,
  },
  markdownWrap: {
    gap: 8,
  },
  botParagraph: {
    fontSize: 14,
    color: Colors.textMain,
    lineHeight: 21,
  },
  botHeading: {
    color: Colors.textMain,
  },
  botHeadingLg: {
    fontSize: 20,
    lineHeight: 26,
    fontWeight: '800',
    marginBottom: 2,
  },
  botHeadingMd: {
    fontSize: 17,
    lineHeight: 23,
    fontWeight: '800',
    marginBottom: 2,
  },
  botHeadingSm: {
    fontSize: 15,
    lineHeight: 21,
    fontWeight: '800',
    marginBottom: 2,
  },
  botHeadingText: {
    color: Colors.textMain,
  },
  botHeadingStrong: {
    fontWeight: '900',
    color: Colors.textMain,
  },
  userRow: {
    alignItems: 'flex-end',
    marginBottom: 12,
  },
  userBubble: {
    backgroundColor: '#FFF1E6',
    borderRadius: 16,
    borderTopRightRadius: 4,
    padding: 14,
    maxWidth: '80%',
    borderWidth: 1,
    borderColor: '#FDBA74',
  },
  userText: {
    fontSize: 14,
    color: Colors.textMain,
    lineHeight: 21,
  },
  // Thinking
  thinkingBubble: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingVertical: 10,
  },
  thinkingText: {
    fontSize: 13,
    color: Colors.textMuted,
    fontStyle: 'italic',
  },
  quoteWrap: {
    borderLeftWidth: 3,
    borderLeftColor: Colors.primary,
    paddingLeft: 10,
    marginVertical: 2,
  },
  quoteText: {
    fontSize: 14,
    lineHeight: 21,
    color: Colors.textMuted,
    fontStyle: 'italic',
  },
  listWrap: {
    gap: 6,
  },
  listRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 8,
  },
  listBullet: {
    width: 12,
    fontSize: 14,
    lineHeight: 21,
    color: Colors.primary,
    fontWeight: '800',
  },
  listNumber: {
    minWidth: 20,
    fontSize: 13,
    lineHeight: 21,
    color: Colors.primary,
    fontWeight: '800',
  },
  listText: {
    flex: 1,
    fontSize: 14,
    lineHeight: 21,
    color: Colors.textMain,
  },
  tableWrap: {
    width: '100%',
    maxWidth: '100%',
    alignSelf: 'stretch',
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: 14,
    overflow: 'hidden',
    backgroundColor: Colors.white,
    marginVertical: 2,
    shadowColor: '#000',
    shadowOpacity: 0.05,
    shadowRadius: 8,
    shadowOffset: { width: 0, height: 3 },
    elevation: 1,
  },
  tableToolbar: {
    paddingHorizontal: 12,
    paddingVertical: 8,
    backgroundColor: '#FCFBF8',
    borderBottomWidth: 1,
    borderBottomColor: Colors.border,
  },
  tableToolbarText: {
    fontSize: 11,
    fontWeight: '700',
    letterSpacing: 0.4,
    textTransform: 'uppercase',
    color: Colors.textMuted,
  },
  detectedBanner: {
    alignSelf: 'flex-start',
    marginBottom: 8,
    backgroundColor: '#FEF3C7',
    borderColor: '#F59E0B',
    borderWidth: 1,
    borderRadius: 999,
    paddingHorizontal: 10,
    paddingVertical: 4,
  },
  detectedBannerText: {
    fontSize: 11,
    lineHeight: 14,
    fontWeight: '800',
    color: '#92400E',
    textTransform: 'uppercase',
    letterSpacing: 0.3,
  },
  cardTableWrap: {
    width: '100%',
    maxWidth: '100%',
    alignSelf: 'stretch',
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: 14,
    overflow: 'hidden',
    backgroundColor: Colors.white,
    marginVertical: 2,
  },
  cardList: {
    padding: 10,
    gap: 10,
    backgroundColor: '#FCFBF8',
  },
  recordCard: {
    backgroundColor: Colors.white,
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: 14,
    overflow: 'hidden',
    flexDirection: 'row',
  },
  recordCardAccent: {
    width: 5,
  },
  recordCardBody: {
    flex: 1,
    padding: 12,
    gap: 10,
  },
  recordCardTop: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    gap: 12,
  },
  recordCardTitleBlock: {
    flex: 1,
    gap: 2,
  },
  recordCardTitle: {
    fontSize: 14,
    lineHeight: 18,
    color: Colors.textMain,
    fontWeight: '800',
  },
  recordCardMeta: {
    fontSize: 12,
    lineHeight: 16,
    color: Colors.textMuted,
  },
  recordCardRight: {
    alignItems: 'flex-end',
    gap: 6,
    maxWidth: '42%',
  },
  recordCardAmount: {
    fontSize: 15,
    lineHeight: 19,
    color: Colors.textMain,
    fontWeight: '800',
    textAlign: 'right',
  },
  recordCardFields: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
  },
  recordField: {
    minWidth: '44%',
    flexGrow: 1,
    paddingHorizontal: 10,
    paddingVertical: 8,
    borderRadius: 10,
    backgroundColor: '#FCFBF8',
    borderWidth: 1,
    borderColor: '#F0ECE6',
  },
  recordFieldLabel: {
    fontSize: 10,
    lineHeight: 13,
    fontWeight: '800',
    letterSpacing: 0.3,
    textTransform: 'uppercase',
    color: Colors.textMuted,
    marginBottom: 3,
  },
  recordFieldValue: {
    fontSize: 13,
    lineHeight: 17,
    color: Colors.textMain,
    fontWeight: '600',
  },
  table: {
    minWidth: 280,
  },
  tableScroll: {
    width: '100%',
    maxWidth: '100%',
  },
  tableScrollContent: {
    flexGrow: 0,
  },
  tableRow: {
    flexDirection: 'row',
    borderTopWidth: 1,
    borderTopColor: Colors.border,
  },
  tableHeaderRow: {
    backgroundColor: Colors.primaryBg,
    borderTopWidth: 0,
  },
  tableBodyRow: {
    backgroundColor: Colors.white,
  },
  tableBodyRowAlt: {
    backgroundColor: '#FCFCFB',
  },
  tableCell: {
    width: 120,
    minWidth: 120,
    paddingHorizontal: 10,
    paddingVertical: 9,
    justifyContent: 'center',
    borderRightWidth: 1,
    borderRightColor: Colors.border,
  },
  tableCellLast: {
    borderRightWidth: 0,
  },
  tableHeaderCell: {
    paddingVertical: 10,
  },
  tableHeaderTextBase: {
    fontSize: 12,
    lineHeight: 18,
    color: Colors.textMain,
    fontWeight: '800',
  },
  tableHeaderTextLeft: {
    textAlign: 'left',
  },
  tableHeaderTextCenter: {
    textAlign: 'center',
  },
  tableHeaderTextRight: {
    textAlign: 'right',
  },
  tableCellTextBase: {
    fontSize: 13,
    lineHeight: 18,
    color: Colors.textMain,
  },
  tableCellTextLeft: {
    textAlign: 'left',
  },
  tableCellTextCenter: {
    textAlign: 'center',
  },
  tableCellTextRight: {
    textAlign: 'right',
    fontVariant: ['tabular-nums'],
  },
  statusPill: {
    alignSelf: 'flex-start',
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 999,
  },
  statusPillRight: {
    alignSelf: 'flex-end',
  },
  statusPillCenter: {
    alignSelf: 'center',
  },
  statusPillText: {
    fontSize: 11,
    lineHeight: 14,
    fontWeight: '800',
    letterSpacing: 0.2,
  },
  // Follow-up chips
  chipsWrap: {
    marginTop: 10,
    gap: 7,
  },
  chip: {
    backgroundColor: Colors.white,
    borderWidth: 1,
    borderColor: '#FDBA74',
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 9,
  },
  chipText: {
    fontSize: 13,
    color: '#9A3412',
    fontWeight: '500',
  },
  // Resolution row (inline, not a separate message)
  resolveRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginTop: 4,
    marginBottom: 8,
    paddingHorizontal: 4,
  },
  resolveText: {
    flex: 1,
    fontSize: 12,
    color: Colors.textMuted,
    fontStyle: 'italic',
  },
  resolveBtn: {
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: 8,
    paddingHorizontal: 14,
    paddingVertical: 6,
    backgroundColor: Colors.white,
  },
  resolveBtnText: {
    fontSize: 13,
    color: Colors.textMain,
    fontWeight: '600',
  },
  // Action buttons (resolution / ticket)
  actionRow: {
    flexDirection: 'row',
    gap: 10,
    marginTop: 12,
  },
  actionBtn: {
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: 10,
    paddingHorizontal: 20,
    paddingVertical: 8,
    backgroundColor: Colors.white,
  },
  actionBtnText: {
    fontSize: 14,
    color: Colors.textMain,
    fontWeight: '600',
  },
  // Stars
  starsRow: {
    flexDirection: 'row',
    gap: 4,
    marginTop: 12,
    justifyContent: 'center',
  },
  // Ended
  endedRow: {
    alignItems: 'center',
    marginTop: 16,
    marginBottom: 8,
  },
  endedText: {
    fontSize: 13,
    color: Colors.textMuted,
    fontStyle: 'italic',
  },
  // Input
  inputRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderTopWidth: 1,
    borderTopColor: Colors.border,
    backgroundColor: Colors.white,
  },
  input: {
    flex: 1,
    height: 44,
    backgroundColor: '#F5F5F4',
    borderRadius: 22,
    paddingHorizontal: 16,
    fontSize: 14,
    color: Colors.textMain,
    borderWidth: 1,
    borderColor: Colors.border,
  },
  sendBtn: {
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: Colors.primary,
    alignItems: 'center',
    justifyContent: 'center',
  },
  sendBtnDisabled: {
    opacity: 0.4,
  },
});
