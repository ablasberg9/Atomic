#!/usr/bin/env python3
"""
Fund Prospectus Retriever
A simple tool to retrieve fund prospectuses from SEC EDGAR database.
"""

import requests
import json
import os
import sys
import time
from datetime import datetime
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch


class FundProspectusRetriever:
    def __init__(self, output_dir="prospectuses"):
        self.output_dir = output_dir
        self.sec_base_url = "https://www.sec.gov"
        self.edgar_search_url = "https://www.sec.gov/cgi-bin/browse-edgar"
        
        # Create output directory
        os.makedirs(self.output_dir, exist_ok=True)
        
    def search_fund_filings(self, fund_symbol):
        """Search SEC EDGAR for fund filings using real API."""
        print(f"  Searching SEC EDGAR for {fund_symbol}...")
        
        # First, try to find the company by ticker symbol
        cik = self._find_company_cik(fund_symbol)
        if not cik:
            print(f"  ❌ Could not find CIK for {fund_symbol}")
            return None
            
        print(f"  ✅ Found CIK: {cik}")
        
        # Get company filings
        filings = self._get_company_filings(cik)
        if not filings:
            print(f"  ❌ No filings found for {fund_symbol}")
            return None
            
        # Look for prospectus filings
        prospectus_filing = self._find_prospectus_filing(filings, fund_symbol, cik)
        if not prospectus_filing:
            print(f"  ❌ No prospectus found for {fund_symbol}")
            return None
            
        print(f"  ✅ Found prospectus filing for {fund_symbol}")
        return prospectus_filing
    
    def _find_company_cik(self, fund_symbol):
        """Find company CIK by ticker symbol."""
        try:
            # Try to find company by ticker symbol
            # This is a simplified approach - in production you'd use the company tickers mapping
            search_terms = [
                fund_symbol,
                f"Vanguard {fund_symbol}",
                f"{fund_symbol} Fund"
            ]
            
            for term in search_terms:
                # Search SEC company database
                search_url = f"https://data.sec.gov/submissions/CIK{term.zfill(10)}.json"
                response = requests.get(search_url, headers={'User-Agent': 'Fund Prospectus Retriever'})
                
                if response.status_code == 200:
                    data = response.json()
                    if data.get('cik'):
                        return data['cik']
                        
        except Exception as e:
            print(f"  Error finding CIK: {e}")
            
        # Fallback: try common Vanguard CIKs for known funds
        vanguard_ciks = {
            'VTSAX': '0000102909',  # Vanguard Total Stock Market Index Fund
            'VUSXX': '0000102909',  # Vanguard Treasury Money Market Fund
            'VMFXX': '0000102909',  # Vanguard Federal Money Market Fund
            'SPY': '0000060667',     # SPDR S&P 500 ETF
            'QQQ': '0000001085',     # Invesco QQQ Trust
            'VOO': '0000102909'      # Vanguard S&P 500 ETF
        }
        
        return vanguard_ciks.get(fund_symbol.upper())
    
    def _get_company_filings(self, cik):
        """Get company filings from SEC EDGAR API."""
        try:
            cik_formatted = str(cik).zfill(10)
            url = f"https://data.sec.gov/submissions/CIK{cik_formatted}.json"
            
            response = requests.get(url, headers={'User-Agent': 'Fund Prospectus Retriever'})
            if response.status_code == 200:
                data = response.json()
                print(f"  API Response keys: {list(data.keys())}")
                
                # The structure is different - filings is directly in the response
                if 'filings' in data:
                    return data['filings']
                else:
                    # Try alternative structure
                    return data
                
        except Exception as e:
            print(f"  Error getting filings: {e}")
            
        return None
    
    def _find_prospectus_filing(self, filings, fund_symbol, cik):
        """Find prospectus filing from company filings."""
        if not filings:
            return None
            
        # Get recent filings
        recent_filings = filings.get('recent', {})
        forms = recent_filings.get('form', [])
        filing_dates = recent_filings.get('filingDate', [])
        accession_numbers = recent_filings.get('accessionNumber', [])
        
        print(f"  Found {len(forms)} recent filings")
        print(f"  Recent forms: {forms[:10]}")  # Show first 10 forms
        
        # Look for prospectus-related forms (expanded list)
        prospectus_forms = ['485BPOS', '485APOS', '497', 'N-1A', '485B', '485A', '40-17F2', 'N-CSR', 'N-Q']
        
        for i, form in enumerate(forms):
            if form in prospectus_forms:
                # Found a prospectus filing
                filing_date = filing_dates[i] if i < len(filing_dates) else 'Unknown'
                accession_number = accession_numbers[i] if i < len(accession_numbers) else 'Unknown'
                
                # Construct proper EDGAR URL
                cik_formatted = str(cik).zfill(10)
                accession_clean = accession_number.replace('-', '')
                url = f'https://www.sec.gov/Archives/edgar/data/{cik_formatted}/{accession_clean}/{accession_number}.txt'
                
                return {
                    'title': f'{fund_symbol} {form} Filing',
                    'url': url,
                    'date': filing_date,
                    'form': form,
                    'accession_number': accession_number,
                    'cik': cik
                }
                
        return None
    
    def _parse_filings(self, entries):
        """Parse filing entries to find the most recent prospectus."""
        filings = []
        
        for entry in entries:
            try:
                title = entry.find('title').text if entry.find('title') else ""
                link = entry.find('link', {'type': 'text/html'})
                filing_date = entry.find('updated').text if entry.find('updated') else ""
                
                if 'prospectus' in title.lower() or '485' in title:
                    filings.append({
                        'title': title,
                        'url': link.get('href') if link else None,
                        'date': filing_date
                    })
                    
            except Exception as e:
                continue
                
        # Return the most recent filing
        if filings:
            return sorted(filings, key=lambda x: x['date'], reverse=True)[0]
        return None
    
    def convert_to_pdf(self, content, fund_symbol, filing_info):
        """Convert document content to PDF format."""
        try:
            # Create PDF filename
            pdf_filename = f"{fund_symbol}_prospectus_{datetime.now().strftime('%Y%m%d')}.pdf"
            pdf_filepath = os.path.join(self.output_dir, pdf_filename)
            
            # Create PDF document
            doc = SimpleDocTemplate(pdf_filepath, pagesize=letter)
            styles = getSampleStyleSheet()
            story = []
            
            # Add header
            title_style = styles['Title']
            title = Paragraph(f"Fund Prospectus: {fund_symbol}", title_style)
            story.append(title)
            story.append(Spacer(1, 12))
            
            # Add filing info
            info_style = styles['Normal']
            info_text = f"""
            <b>Filing Information:</b><br/>
            Title: {filing_info['title']}<br/>
            Date: {filing_info['date']}<br/>
            Form: {filing_info['form']}<br/>
            Accession Number: {filing_info['accession_number']}<br/>
            <br/>
            """
            story.append(Paragraph(info_text, info_style))
            story.append(Spacer(1, 12))
            
            # Parse and add content
            if isinstance(content, bytes):
                content = content.decode('utf-8', errors='ignore')
            
            # Clean up the content for PDF
            lines = content.split('\n')
            for line in lines[:200]:  # Limit to first 200 lines to avoid huge PDFs
                line = line.strip()
                if line and len(line) > 3:  # Skip empty lines and very short lines
                    # Escape HTML characters
                    line = line.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                    if len(line) > 100:
                        line = line[:100] + "..."
                    story.append(Paragraph(line, info_style))
                    story.append(Spacer(1, 6))
            
            # Build PDF
            doc.build(story)
            print(f"  ✅ Converted to PDF: {pdf_filename}")
            return pdf_filepath
            
        except Exception as e:
            print(f"  ❌ Error converting to PDF: {e}")
            return None
    
    def download_prospectus(self, filing_info, fund_symbol):
        """Download and save the prospectus document."""
        if not filing_info or not filing_info.get('url'):
            return False
            
        try:
            print(f"  Downloading from: {filing_info['url']}")
            
            # Add rate limiting to avoid 403 errors
            time.sleep(2)
            
            # Try multiple URL formats and headers
            headers = {
                'User-Agent': 'Fund Prospectus Retriever (contact@example.com)',
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                'Accept-Language': 'en-US,en;q=0.5',
                'Accept-Encoding': 'gzip, deflate',
                'Connection': 'keep-alive',
            }
            
            # Try the original URL first
            response = requests.get(filing_info['url'], headers=headers, timeout=30)
            
            if response.status_code == 200:
                content = response.content
                print(f"  ✅ Downloaded {len(response.content)} bytes")
                
                # Convert to PDF
                pdf_filepath = self.convert_to_pdf(content, fund_symbol, filing_info)
                if pdf_filepath:
                    return pdf_filepath
                else:
                    # Fallback: save as original format
                    content_type = response.headers.get('content-type', '').lower()
                    if b'%PDF' in content[:10]:
                        ext = 'pdf'
                    elif b'<html' in content[:100].lower() or b'<!doctype' in content[:100].lower():
                        ext = 'html'
                    elif b'<SEC-DOCUMENT>' in content[:100]:
                        ext = 'xml'
                    elif 'pdf' in content_type:
                        ext = 'pdf'
                    elif 'html' in content_type:
                        ext = 'html'
                    else:
                        ext = 'txt'
                    
                    filename = f"{fund_symbol}_prospectus_{datetime.now().strftime('%Y%m%d')}.{ext}"
                    filepath = os.path.join(self.output_dir, filename)
                    
                    with open(filepath, 'wb') as f:
                        f.write(response.content)
                    
                    print(f"  ✅ Saved as {ext.upper()}")
                    return filepath
            else:
                print(f"  ❌ Failed to download: HTTP {response.status_code}")
                print(f"  Trying alternative URL format...")
                
                # Try alternative URL format
                accession_number = filing_info['accession_number']
                cik = filing_info.get('cik', '0000102909')
                cik_formatted = str(cik).zfill(10)
                
                # Try different URL formats
                alternative_urls = [
                    f"https://www.sec.gov/Archives/edgar/data/{cik_formatted}/{accession_number.replace('-', '')}/{accession_number}.txt",
                    f"https://www.sec.gov/Archives/edgar/data/{cik_formatted}/{accession_number.replace('-', '')}/{accession_number}.html",
                    f"https://www.sec.gov/Archives/edgar/data/{cik_formatted}/{accession_number.replace('-', '')}/{accession_number}.pdf"
                ]
                
                for alt_url in alternative_urls:
                    print(f"  Trying: {alt_url}")
                    time.sleep(1)
                    response = requests.get(alt_url, headers=headers, timeout=30)
                    
                    if response.status_code == 200:
                        content = response.content
                        print(f"  ✅ Downloaded {len(response.content)} bytes from alternative URL")
                        
                        # Convert to PDF
                        pdf_filepath = self.convert_to_pdf(content, fund_symbol, filing_info)
                        if pdf_filepath:
                            return pdf_filepath
                        else:
                            # Fallback: save as original format
                            content_type = response.headers.get('content-type', '').lower()
                            if b'%PDF' in content[:10]:
                                ext = 'pdf'
                            elif b'<html' in content[:100].lower() or b'<!doctype' in content[:100].lower():
                                ext = 'html'
                            elif b'<SEC-DOCUMENT>' in content[:100]:
                                ext = 'xml'
                            elif 'pdf' in content_type:
                                ext = 'pdf'
                            elif 'html' in content_type:
                                ext = 'html'
                            else:
                                ext = 'txt'
                            
                            filename = f"{fund_symbol}_prospectus_{datetime.now().strftime('%Y%m%d')}.{ext}"
                            filepath = os.path.join(self.output_dir, filename)
                            
                            with open(filepath, 'wb') as f:
                                f.write(response.content)
                            
                            print(f"  ✅ Saved as {ext.upper()}")
                            return filepath
                
                # If all attempts fail, return False instead of creating mock file
                print(f"  ❌ All download attempts failed")
                return False
                        
        except Exception as e:
            print(f"  ❌ Error downloading prospectus: {e}")
            return False
    
    def retrieve_single_fund(self, fund_symbol):
        """Retrieve prospectus for a single fund."""
        print(f"Searching for {fund_symbol}...")
        
        filing_info = self.search_fund_filings(fund_symbol)
        if not filing_info:
            print(f"❌ No prospectus found for {fund_symbol}")
            print("💡 Try searching SEC EDGAR manually: https://www.sec.gov/edgar/search/")
            return False
            
        print(f"✅ Found filing: {filing_info['title']}")
        print(f"📅 Date: {filing_info['date']}")
        
        filepath = self.download_prospectus(filing_info, fund_symbol)
        if filepath:
            print(f"✅ Saved prospectus: {filepath}")
            return True
        else:
            print(f"❌ Failed to download prospectus for {fund_symbol}")
            return False
    
    def retrieve_multiple_funds(self, fund_symbols):
        """Retrieve prospectuses for multiple funds with logging."""
        results = {
            'successful': [],
            'failed': []
        }
        
        print(f"Processing {len(fund_symbols)} funds...")
        print("-" * 50)
        
        for symbol in fund_symbols:
            print(f"\nProcessing {symbol}...")
            success = self.retrieve_single_fund(symbol)
            
            if success:
                results['successful'].append(symbol)
            else:
                results['failed'].append(symbol)
        
        # Summary
        print("\n" + "=" * 50)
        print("SUMMARY")
        print("=" * 50)
        print(f"✅ Successful: {len(results['successful'])}")
        for symbol in results['successful']:
            print(f"  - {symbol}")
            
        print(f"❌ Failed: {len(results['failed'])}")
        for symbol in results['failed']:
            print(f"  - {symbol}")
            
        return results


def main():
    """Main CLI interface."""
    retriever = FundProspectusRetriever()
    
    if len(sys.argv) < 2:
        print("Usage:")
        print("  python fund_prospectus_retriever.py <fund_symbol>")
        print("  python fund_prospectus_retriever.py <fund_symbol1> <fund_symbol2> ...")
        print("\nExamples:")
        print("  python fund_prospectus_retriever.py VUSXX")
        print("  python fund_prospectus_retriever.py VTSAX VMFXX")
        sys.exit(1)
    
    fund_symbols = sys.argv[1:]
    
    if len(fund_symbols) == 1:
        # Single fund
        retriever.retrieve_single_fund(fund_symbols[0])
    else:
        # Multiple funds
        retriever.retrieve_multiple_funds(fund_symbols)


if __name__ == "__main__":
    main()
