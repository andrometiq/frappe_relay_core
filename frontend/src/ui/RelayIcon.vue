<script setup>
import { computed } from 'vue'
import {
  Activity, AlertCircle, ArrowDown, AtSign, ArrowLeft, ArrowUp, ArrowUpRight, BookOpen, Calendar, Camera, ChartColumn, ListOrdered, Bookmark, Bot, Briefcase, Building2, Check, ChevronDown, ChevronLeft, ChevronRight,
  Circle, ClipboardList, Clock, Copy, CreditCard, CornerUpLeft, Download, ExternalLink, File, FileText,
  Filter, Folder, FolderInput, FolderMinus, GitBranch, Globe, Grid, Image, Inbox, Info, Link, List, LoaderCircle, Lock,
  LogOut, Mail, MapPin, Megaphone, Menu, MessageCircle, MessageSquare, Mic, Monitor, Moon, MoreHorizontal,
  MoreVertical, Music, PanelRight, PanelsTopLeft, Paperclip, PenLine, Phone, Play, Plus, Radio, RefreshCw,
  Repeat, Scan, Search, Send, Settings, Smile, Sparkles, Square, SquareCheck, Star, Sticker, Sun, Ticket, Trash, Truck, Upload, User,
  UserCheck, UserX, Users, Video, Vote, X, Zap,
} from '@lucide/vue'

const props = defineProps({ name: { type: String, default: 'circle' }, size: { type: [String, Number], default: 16 } })
const icons = { Activity, AlertCircle, ArrowDown, AtSign, ArrowLeft, ArrowUp, ArrowUpRight, BookOpen, Calendar, Camera, ChartColumn, ListOrdered, Bookmark, Bot, Briefcase, Building2, Check, ChevronDown, ChevronLeft, ChevronRight, Circle, ClipboardList, Clock, Copy, CreditCard, CornerUpLeft, Download, ExternalLink, File, FileText, Filter, Folder, FolderInput, FolderMinus, GitBranch, Globe, Grid, Image, Inbox, Info, Link, List, LoaderCircle, Lock, LogOut, Mail, MapPin, Megaphone, Menu, MessageCircle, MessageSquare, Mic, Monitor, Moon, MoreHorizontal, MoreVertical, Music, PanelRight, PanelsTopLeft, Paperclip, PenLine, Phone, Play, Plus, Radio, RefreshCw, Repeat, Scan, Search, Send, Settings, Smile, Sparkles, Square, SquareCheck, Star, Sticker, Sun, Ticket, Trash, Truck, Upload, User, UserCheck, UserX, Users, Video, Vote, X, Zap }
const aliases = { 'check-square': 'SquareCheck', 'edit-2': 'PenLine', 'edit-3': 'PenLine', 'trash-2': 'Trash', 'link-2': 'Link', film: 'Video', key: 'Lock', building: 'Building2', layout: 'PanelsTopLeft' }
const component = computed(() => {
  const pascal = props.name.split('-').map(part => part.charAt(0).toUpperCase() + part.slice(1)).join('')
  return icons[aliases[props.name] || pascal] || icons.Circle
})
</script>

<template><component :is="component" :size="size" :stroke-width="1.7" aria-hidden="true" /></template>
